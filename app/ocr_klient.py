"""
Klient til OCR-containeren, med Tesseract som faldskærm.

Rækkefølgen er ikke tilfældig. OCR er hovedvejen for jer: målt på 60 af
familiens varer kender Open Food Facts kun hver tiende med ingrediensliste.
Derfor må en nede OCR-container ikke betyde "ingen OCR" — så falder vi
tilbage til Tesseract i appens eget image. Dårligere, men ikke dødt.

Grænsen mellem de to lag: containeren leverer tegn, appen lægger
betydning på (sektionsudklip og oprydning her, allergener i matcher.py).
"""

from __future__ import annotations

import collections
import datetime as dt
import itertools
import json
import math
import os
import queue
import re
import threading
import time
from collections.abc import Callable, Iterable
from functools import lru_cache
from pathlib import Path

import httpx

from .ocr import HUL, efterbehandl, read_declaration

OCR_URL = os.getenv("OCR_URL", "http://ocr:8000")
OCR_TIMEOUT = float(os.getenv("OCR_TIMEOUT", "30"))


# Hvilken læser en gemt læsning kom fra: fingeraftrykket af ocr_service/. Ændres
# den, læses billederne igen. tests/test_laesning.py siger til, hvis det glemmes.
LAESER = "8833601c835c"

# De seneste læsninger, til /api/diagnostik: hvor blev tiden af? Kun i
# hukommelsen, og uden hvilken vare det var.
SENESTE: collections.deque = collections.deque(maxlen=50)
_tur = threading.Lock()
# Forlæsningen har ÉN tråd og en kø. Som baggrundsopgaver tog hvert ventende
# billede en af de fyrre tråde, hele appen deler: hang læseren, stod også
# opslagene stille.
# Deklarationer (0) før forsider (1): forsiden giver kun et navneforslag, og på
# deklarationen venter der tit et menneske.
_koe: queue.PriorityQueue = queue.PriorityQueue(maxsize=200)
_nr = itertools.count()
_i_koe: set[Path] = set()
# Forsider, læseren ikke fik noget ud af. Kun i hukommelsen: er det læseren, der
# var nede, skal de prøves igen, men ikke hver gang listen males.
_proevet: dict[Path, float] = {}
PROEV_IGEN = 600.0
_start = threading.Lock()
_arbejder: threading.Thread | None = None
_spoerger = 0           # mennesker, der venter nu; de går foran køen
# Svarede læseren ikke, spørges den ikke igen det næste minut. Så venter den
# første i en halv minut, og resten får reservelæseren med det samme.
NEDE_I = 60.0
_nede_til = 0.0


def _noter(start: float, ventet: float, motor: str) -> None:
    sek = round(time.monotonic() - start, 1)
    SENESTE.appendleft({
        "kl": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "sekunder": sek, "ventede_paa_tur": round(ventet, 1), "motor": motor,
    })
    if sek > 5:
        print(f"langsom læsning: {sek} s, heraf {ventet:.1f} s i kø, motor {motor}", flush=True)


def laest_fil(foto: Path) -> Path:
    return foto.with_name(foto.stem + ".laest.json")


def _gemt(foto: Path) -> dict | None:
    try:
        d = json.loads(laest_fil(foto).read_text(encoding="utf-8"))
        return d["svar"] if d["laeser"] == LAESER else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _svar(foto: Path) -> dict | None:
    """
    Læserens rå svar på et gemt billede. Det læses én gang: straks billedet er
    modtaget (forlaes), eller når nogen spørger. Kommer spørgsmålet midt i
    læsningen, ventes der på den, der er i gang, i stedet for at begynde forfra.

    Kun tegnene gemmes. Udklip og allergentjek køres hver gang, så en ny regel
    også gælder et gammelt billede.
    """
    start = time.monotonic()
    if (svar := _gemt(foto)) is not None:
        return svar
    with _tur:
        ventet = time.monotonic() - start
        if (svar := _gemt(foto)) is not None:
            return svar
        svar = _fra_tjeneste(foto.read_bytes())
        if svar is not None:
            _noter(start, ventet, "rapidocr")
            fil = laest_fil(foto)
            ny = fil.with_suffix(".ny")
            try:
                ny.write_text(json.dumps({"laeser": LAESER, "svar": svar}, ensure_ascii=False),
                              encoding="utf-8")
                ny.replace(fil)
                if not foto.exists():       # slettet, mens det blev læst
                    fil.unlink(missing_ok=True)
            except OSError:
                pass                        # fuld disk: læsningen gælder stadig
    return svar


def _arbejd() -> None:
    while True:
        prio, _, foto = _koe.get()
        try:
            while _spoerger:
                time.sleep(0.05)
            svar = _svar(foto)
            # Var læseren nede, skal den prøves igen, når den er tilbage. Svarede
            # den uden tekst, eller kunne svaret ikke gemmes, er der intet vundet
            # ved at spørge igen med det samme.
            if prio and (time.monotonic() >= _nede_til if svar is None else _gemt(foto) is None):
                _proevet[foto] = time.monotonic()
        except Exception as e:
            # Kun typen: stien har stregkoden i sig, og den hører ikke til i loggen.
            print(f"forlæsning fejlede: {type(e).__name__}", flush=True)
            _proevet[foto] = time.monotonic()
        finally:
            _i_koe.discard(foto)
            _koe.task_done()


def forlaes(foto: Path, prio: int = 0) -> None:
    """Bestil en læsning efter en upload. Vender tilbage med det samme; går den
    tabt (genstart, fuld kø), bliver billedet læst, når nogen åbner det."""
    global _arbejder
    with _start:
        if _arbejder is None or not _arbejder.is_alive():
            _arbejder = threading.Thread(target=_arbejd, daemon=True, name="forlaesning")
            _arbejder.start()
        if foto in _i_koe:
            return
        _i_koe.add(foto)
    try:
        _koe.put_nowait((prio, next(_nr), foto))
    except queue.Full:
        _i_koe.discard(foto)


# Når der er ro (0.78.0): billeder, ingen har spurgt til, læses ét ad gangen med god luft imellem. Så er
# butikkens navn fundet, og efter en ny læser bliver de gamle læsninger afløst, uden at nogen venter på det.
RO_PAUSE = 15.0         # sekunder mellem to billeder. Et tager 2-4, så serveren har stadig luft til alt andet
RO_RUNDE = 600.0        # mellem to gennemgange af listen
RO_IGEN = 6 * 3600.0    # et billede, det gik galt med, prøves ikke igen hele tiden


_i_ro: dict[Path, float] = {}       # hvornår de sidst blev taget herfra


def _er_ro() -> bool:
    """Ingen venter, intet er bestilt, og læseren svarer."""
    return not _spoerger and not _i_koe and time.monotonic() >= _nede_til


def naeste_i_ro(fotos: Iterable[Path]) -> Path | None:
    """Det første billede på listen, der ikke er læst af den læser, vi har nu.

    `_i_ro` for sig: svarer læseren slet ikke, er billedet ikke i `_proevet`. Er det billedet selv, der vælter
    læseren eller tager over OCR_TIMEOUT, blev den ellers væltet igen i hver runde, og imens måtte alle nøjes med reserven."""
    for foto in fotos:
        sidst = max(_proevet.get(foto, -RO_IGEN), _i_ro.get(foto, -RO_IGEN))
        if time.monotonic() - sidst >= RO_IGEN and foto.exists() and _gemt(foto) is None:
            return foto
    return None


def start_i_ro(hent: Callable[[], list[Path]]) -> None:
    """`hent`: alle billeder, de nyeste først. Den spørges forfra hver runde, så slettede og nye er med."""
    def loekke() -> None:
        while True:
            time.sleep(RO_PAUSE)
            try:
                fotos = iter(hent())
                while (foto := naeste_i_ro(fotos)) is not None:
                    while not _er_ro():
                        time.sleep(RO_PAUSE)
                    _i_ro[foto] = time.monotonic()
                    forlaes(foto, prio=2)
                    time.sleep(RO_PAUSE)
            except Exception as e:      # kun typen: stien har stregkoden i sig
                print(f"læsning i ro fejlede: {type(e).__name__}", flush=True)
            time.sleep(RO_RUNDE)

    threading.Thread(target=loekke, daemon=True, name="i-ro").start()


def _med_mere(svar: dict) -> dict:
    """Læste tjenesten billedet to gange, hører den anden læsning til det, der står på
    pakken: et fund dér bliver sagt, og det kan ikke svares »fri« i flok."""
    ud = efterbehandl(svar["text"], svar.get("confidence", 0.0))
    if mere := (svar.get("mere") or "").strip():
        # For sig: »kan indeholde spor af« og fejllæste ord findes kun, når den dømmes som sin egen tekst.
        ud["mere"] = efterbehandl(mere, 0.0)["text"]
        ud["raw"] += "\n\n" + efterbehandl(mere, 0.0)["raw"]
    return _med_huller(ud, svar)


def _uden_hul(tekst: str) -> str:
    return re.sub(r"\s+", "", tekst.replace(HUL, ""))


def _med_huller(ud: dict, svar: dict) -> dict:
    """
    Sætter HUL dér i teksten, hvor læseren så en linje, den ikke kunne læse. `huller` er, hvor
    mange der er i ingredienslisten; dem i opskriften eller adressen er ligegyldige.

    Mærket må aldrig ændre, hvad der bliver klippet ud. Gør det det, bliver teksten, som den var,
    og så siges det kun, AT der mangler en linje. Teksten uden mærker dømmes også, se _med_mere().
    """
    linjer, hvor = svar["text"].split("\n"), svar.get("huller")
    hvor = sorted({i for i in hvor if type(i) is int and 0 <= i <= len(linjer)}) if isinstance(hvor, list) else []
    ud["huller"] = 0
    if not hvor:
        return ud
    for i in reversed(hvor):
        linjer.insert(i, HUL)
    med = efterbehandl("\n".join(linjer), ud["confidence"])
    if _uden_hul(med["text"]) != _uden_hul(ud["text"]):
        ud["huller"] = len(hvor)
        return ud
    ud["huller"] = med["text"].count(HUL)
    if ud["huller"]:
        ud["mere"] = "\n".join(t for t in (ud.get("mere"), ud["text"]) if t)
        ud["text"] = med["text"]
    if _uden_hul(med["raw"]) == _uden_hul(efterbehandl(svar["text"], 0.0)["raw"]):
        ud["raw"] = med["raw"] + ud["raw"][len(efterbehandl(svar["text"], 0.0)["raw"]):]
    return ud


@lru_cache(maxsize=5000)
def _husket_tekst(fil: Path, skrevet: int) -> tuple[str | None, bool]:
    """(teksten, er den fra den læser, vi har nu). `skrevet`: læses billedet igen, er filen en anden."""
    try:
        d = json.loads(fil.read_text(encoding="utf-8"))
        return (_med_mere(d["svar"])["text"] if d["svar"].get("text") else None), d["laeser"] == LAESER
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None, False


@lru_cache(maxsize=5000)
def _husket_raa(fil: Path, skrevet: int) -> str:
    try:
        svar = json.loads(fil.read_text(encoding="utf-8"))["svar"]
        return f"{svar.get('text') or ''}\n{svar.get('mere') or ''}"
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""


def raa_tekst(foto: Path) -> str:
    """Alt, der er læst på et billede, også før en ny læser. Til det, der ikke er en dom: butikkens navn. Bestiller intet."""
    fil = laest_fil(foto)
    try:
        return _husket_raa(fil, fil.stat().st_mtime_ns)
    except OSError:
        return ""


def gemt_tekst(foto: Path) -> str | None:
    """
    Kun ingredienslisten fra et gemt billede, husket: en liste spørger om hvert billede for hvert allergen, og
    udklippet koster 6 ms hver gang. Der ventes aldrig; er det ikke læst, er det bestilt.

    Er læseren skiftet, læses billedet igen, men til da gælder den GAMLE læsning. Ellers blev hver vare, der er gul,
    fordi et nyt billede nævner noget, grøn igen ved en opdatering, til køen nåede den.
    """
    fil = laest_fil(foto)
    gammel = None
    try:
        tekst, gaelder = _husket_tekst(fil, fil.stat().st_mtime_ns)
        if gaelder and tekst is not None:
            return tekst
        gammel = None if gaelder else tekst
    except OSError:
        pass
    hvad, d = gemt_laesning(foto)
    return d.get("text") if hvad == "læst" else gammel


def laes_foto(foto: Path) -> dict:
    global _spoerger
    with _start:
        _spoerger += 1
    try:
        svar = _svar(foto)
    finally:
        with _start:
            _spoerger -= 1
    return _faerdig(svar, foto.read_bytes)


def gemt_laesning(foto: Path) -> tuple[str, dict | None]:
    """
    Et ÆLDRE billede, der kun skal spørges om, hvad det nævnte. Der ventes aldrig.
    ("læst", læsningen), ("venter", None) når det er bestilt, eller ("ulæseligt", None).
    """
    if (svar := _gemt(foto)) is not None:
        if not svar.get("text"):
            return "ulæseligt", None
        return "læst", _med_mere(svar)
    if time.monotonic() - _proevet.get(foto, -PROEV_IGEN) < PROEV_IGEN:
        return "ulæseligt", None
    forlaes(foto, prio=1)
    return "venter", None


# Familiens egne 45 billeder: de læselige ligger på 86-99 %, det ene, der kun kunne læses
# i stumper, på 76 (0.54.0).
SVAERT = 80
_duer: dict[Path, str] = {}


def billedfejl(foto: Path) -> str | None:
    """
    Skal billedet af ingredienserne tages om? "ulaeseligt" (ikke ét ord), "svaert"
    (i stumper), "" når det er godt nok, og None, når det ikke er læst endnu. Så er det
    bestilt. Der ventes aldrig. Et billede ændrer sig ikke, så svaret huskes.
    """
    if foto in _duer:
        return _duer[foto]
    if (svar := _gemt(foto)) is None:
        gemt_laesning(foto)
        return None
    if len(_duer) > 5000:
        _duer.clear()
    _duer[foto] = ("ulaeseligt" if not svar.get("text")
                   else "svaert" if svar.get("confidence", 0.0) < SVAERT else "")
    return _duer[foto]


def er_laest(foto: Path) -> bool:
    """Har læseren svaret på det med noget tekst? Bestiller intet."""
    return bool((_gemt(foto) or {}).get("text"))


def forsidemaal(foto: Path) -> list[dict]:
    """Forsidens linjer med størrelse, når den er læst (0.59.0). Bestiller intet."""
    m = (_gemt(foto) or {}).get("maal")
    # En mærkelig linje springes over: den må ikke koste hele forslaget. Længden: gættet på et
    # mærke koster mere, jo længere linjen er.
    return [{**l, "t": l["t"][:120]} for l in m[:40] if isinstance(l, dict) and isinstance(l.get("t"), str)
            and all(type(l.get(n)) in (int, float) and math.isfinite(l[n]) for n in "shbxy")] if isinstance(m, list) else []


def forsidetekst(foto: Path) -> str | None:
    """
    Tegnene fra en forside, hvis den er læst. Ellers None, og så er den bestilt:
    spørg igen om lidt. Der ventes aldrig her. Åbnes en liste med tyve ulæste
    forsider, stod den, der skulle bruge en deklaration, ellers bag dem alle.
    """
    if (svar := _gemt(foto)) is not None:
        return svar.get("text") or ""
    if time.monotonic() - _proevet.get(foto, -PROEV_IGEN) < PROEV_IGEN:
        return ""
    forlaes(foto, prio=1)
    return None


def _fra_tjeneste(data: bytes) -> dict | None:
    """Rå tekst fra OCR-containeren, eller None hvis den ikke svarer."""
    global _nede_til
    start = time.monotonic()
    if start < _nede_til:
        return None
    try:
        r = httpx.post(
            f"{OCR_URL}/ocr",
            files={"image": ("foto.jpg", data, "application/octet-stream")},
            timeout=OCR_TIMEOUT,
        )
        r.raise_for_status()
        svar = r.json()
    except httpx.TransportError as e:
        # Hang den, så giv den ro. Blev der sagt nej, er den nok ved at genstarte,
        # og så er den tilbage om få sekunder.
        _nede_til = time.monotonic() + (NEDE_I if isinstance(e, httpx.TimeoutException) else 5)
        _noter(start, 0.0, f"læseren svarede ikke ({type(e).__name__})")
        return None
    except Exception as e:
        # Den svarede, men ikke med en læsning. Uden det her så man kun »tesseract« og aldrig hvorfor.
        _noter(start, 0.0, f"læseren fejlede ({type(e).__name__})")
        print(f"læseren fejlede: {type(e).__name__} {getattr(getattr(e, 'response', None), 'status_code', '')}", flush=True)
        return None
    if not svar.get("ok"):
        _noter(start, 0.0, "læseren kunne ikke læse billedet")
        return None
    # Uden et eneste ord er også et svar, og det gemmes: billedet skal tages om.
    return svar if (svar.get("text") or "").strip() else {**svar, "text": ""}


def laes_deklaration(data: bytes) -> dict:
    """
    Læser en varedeklaration. Returnerer samme form som read_declaration,
    plus 'engine' så frontend og logs kan se, hvilken vej der blev brugt.
    """
    return _faerdig(_fra_tjeneste(data), lambda: data)


def _faerdig(svar: dict | None, hent) -> dict:
    if svar is not None and svar["text"]:
        ud = _med_mere(svar)
        ud["engine"] = svar.get("engine", "rapidocr")
        ud["linjer"] = svar.get("linjer", 0)
        return ud

    start = time.monotonic()
    ud = read_declaration(hent())
    _noter(start, 0.0, "tesseract")
    ud["engine"] = "tesseract"
    if ud.get("ok"):
        ud["hint"] = (ud.get("hint", "") + " (OCR-tjenesten svarede ikke — "
                      "brugte den indbyggede læsning, som er svagere.)").strip()
    return ud
