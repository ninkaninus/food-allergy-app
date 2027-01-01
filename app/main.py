from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import io
import mimetypes
import os
import re
import secrets
import shutil
import threading
from contextlib import contextmanager
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

import httpx

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import besked, butikker, telefonlogin
from . import mappe as mappen
from . import ingredients as ix
from . import off
from .auth import (
    COOKIE,
    SESSION_DAYS,
    current_user,
    afsender,
    forsoeg_fejlede,
    forsoeg_lykkedes,
    forny_session,
    hash_password,
    require_user,
    spaerret,
    tag_forsoeg,
    issue_session,
    _hash_token,
    mangler_telefonlogin,
    logget_ind_som,
    MIDLERTIDIG_DAGE,
    require_admin,
    require_curator,
    revoke_alle,
    revoke_session,
    validate_new_password,
    verify_password,
)
from .db import DATA_DIR, RULES, SessionLocal, default_household, get_session, init_db
from .matcher import Basis, State, aggregate, fold, ingredients_hash, normalize
from .frugt import EGNE_FRA, foelges_med
from .grupper import ANDET, GRUPPER, gaet_navn, gruppe, slags
from .ocr import BILLEDTYPER, HUL, billedplads
from .stortnavn import er_navn_paa_mad, stort_navn
from .navneforslag import forslag as navneforslag, fra_etiket, samlet as samlet_navn
from .soegeord import OGSAA
from .version import VERSION
from .models import (
    Allergen,
    BeskedModtager,
    Gentjek,
    Household,
    Invitation,
    Medlem,
    GYLDIGE_ROLLER,
    MappeArk,
    ProductButik,
    ProductIngredient,
    ProductPhoto,
    User,
    Varsel,
    Product,
    Profile,
    ProfileAllergen,
    ReviewItem,
    Person,
    PersonValg,
    SessionToken,
    Svarlog,
    Telefonlogin,
    Verdict,
    now,
)

# Familiens beslutning 30. december 2026: »fri« kræver et billede af forsiden. Ud
# over stregkoden er det det eneste, den, der står i butikken, selv kan holde
# varen op imod. Kan slås fra i nødstilfælde uden en ny udgivelse.
KRAEV_FORSIDE = os.getenv("KRAEV_FORSIDE", "1") != "0"

# docs_url/redoc_url/openapi_url slået fra: appen ligger åbent på
# internettet, og /docs er et komplet kort over alle ruter — også de
# skrivende. Det offentlige er dommen og listen, ikke API-fladen.
app = FastAPI(title="AllergiScan", version=VERSION,
              docs_url=None, redoc_url=None, openapi_url=None)
STATIC = Path(__file__).parent / "static"


class Vagt:
    """
    Det, der skal afvises, før en rute overhovedet ser det. Ren ASGI, så
    kroppen ikke læses for at tjekke dens længde.

    - En upload over 32 MB: den blev før skrevet til disken, FØR login og
      størrelse blev tjekket. (Den største lovlige er et foto på 30 MB.)
    - Mere end 64 KB fra en, der ikke er logget ind. Kun billeder er så store, og de blev
      lagt i /tmp, FØR login blev tjekket: tyve halve uploads fyldte den, og så kunne
      familien ikke gemme et billede (0.44.1).
    - `Range` med flere stykker: Starlette bruger kvadratisk tid på dem, og
      ingen browser spørger sådan om vores filer.
    - Headere, der siger til browseren, hvad ingen må gøre med siden.
    """

    LOFT = 32 * 1024 * 1024
    LOFT_UDEN_LOGIN = 64 * 1024     # login-formularen er det eneste, en fremmed sender
    HEADERE = [
        (b"x-content-type-options", b"nosniff"),
        (b"content-security-policy", b"frame-ancestors 'none'"),
        (b"referrer-policy", b"same-origin"),
        # Husket et år: så kan et fremmed netværk ikke få telefonen til at bruge http.
        (b"strict-transport-security", b"max-age=31536000"),
    ]

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        h = dict(scope["headers"])
        # Browseren siger selv, hvilken side et kald kommer fra. SameSite=lax stopper kun fremmede domæner, ikke
        # en anden side på det samme (fx en anden tjeneste hjemme på et nabonavn).
        if scope["method"] not in ("GET", "HEAD", "OPTIONS") and (fra := h.get(b"origin")):
            if fra.split(b"://", 1)[-1].lower() != h.get(b"host", b"").lower():
                r = JSONResponse({"detail": "Kaldet kom fra en anden side end appen."}, status_code=403)
                return await r(scope, receive, send)
        try:
            laengde = int(h.get(b"content-length", b"0"))
        except ValueError:
            laengde = 0
        if b"," in h.get(b"range", b""):
            scope = {**scope, "headers": [x for x in scope["headers"] if x[0] != b"range"]}
        set_ = 0
        loft = self.LOFT
        # Uden Content-Length kan den blive hvad som helst, så da spørges der også.
        if laengde > self.LOFT_UDEN_LOGIN or b"transfer-encoding" in h:
            # I en tråd: databasen må aldrig røres på den fælles løkke.
            if not await run_in_threadpool(_er_logget_ind, scope):
                loft = self.LOFT_UDEN_LOGIN

        async def modtag():
            nonlocal set_
            besked = await receive()
            set_ += len(besked.get("body", b""))
            # Uden Content-Length kendes størrelsen først undervejs.
            return {"type": "http.disconnect"} if set_ > loft else besked

        async def svar(besked):
            if besked["type"] == "http.response.start":
                har = {k.lower() for k, _ in besked["headers"]}
                # Familiens svar må hverken ligge i telefonens lager efter log ud eller hos Cloudflare, som gemmer alt,
                # der ender på .css eller .js, og /api/scan/<stregkode>.css er den samme adresse som uden.
                if scope["path"].startswith("/api/") and b"cache-control" not in har:
                    besked = {**besked, "headers": [*besked["headers"], (b"cache-control", b"no-store")]}
                besked = {**besked, "headers": [
                    *besked["headers"], *(x for x in self.HEADERE if x[0] not in har)]}
            await send(besked)

        if laengde > self.LOFT:
            r = JSONResponse({"detail": "Filen er for stor."}, status_code=413)
            return await r(scope, receive, svar)
        if laengde > loft:
            r = JSONResponse({"detail": "Log ind for at sende billeder."}, status_code=401)
            return await r(scope, receive, svar)
        await self.app(scope, modtag, svar)


def _er_logget_ind(scope) -> bool:
    with SessionLocal() as db:
        return current_user(Request(scope), db) is not None


app.add_middleware(Vagt)


def _kan_skrive() -> None:
    """
    Kan appen gemme et billede? Uden særlige rettigheder kan selv root kun skrive i
    mapper, den ejer. Svigter det, skal appen IKKE starte: så ruller udgivelsen tilbage
    af sig selv, i stedet for at en forælder opdager det med pakken i hånden.
    """
    billeder = DATA_DIR / "billeder"
    for mappe in (DATA_DIR, billeder):
        proeve = mappe / f".proeve-{secrets.token_hex(4)}"
        try:
            mappe.mkdir(parents=True, exist_ok=True)
            proeve.write_bytes(b"")
            proeve.unlink()
        except OSError as e:
            raise RuntimeError(f"Appen kan ikke skrive i {mappe} ({e.strerror}). Se deploy/UNRAID.md, »Rettigheder«.") from e
    noegle = DATA_DIR / "besked-noegle.pem"
    if noegle.exists() and not os.access(noegle, os.R_OK):
        # Ingen grund til at holde appen lukket; kun beskederne til telefonerne mangler.
        print(f"ADVARSEL: {noegle} kan ikke læses, så beskeder til telefoner virker ikke.", flush=True)


@app.on_event("startup")
def _startup() -> None:
    _kan_skrive()
    init_db()
    besked.start(_venter_paa_svar)
    threading.Thread(target=_varm_op, daemon=True, name="opvarmning").start()
    if os.getenv("LAES_I_RO", "1") == "1":
        from .ocr_klient import start_i_ro

        start_i_ro(_alle_billeder)


def _alle_billeder() -> list[Path]:
    mappe_ = _billedmappe()
    with SessionLocal() as db:
        return [mappe_ / f for f in db.scalars(select(ProductPhoto.fil).order_by(ProductPhoto.taget_at.desc(), ProductPhoto.id.desc()))]


def _varm_op() -> None:
    """Motoren husker sine svar, men glemmer dem ved en genstart. Den første, der åbner
    listen, skal ikke betale for det."""
    try:
        with SessionLocal() as db:
            for hh_id in db.scalars(select(Household.id).order_by(Household.id)).all():
                _koen(db, hh_id)
    except Exception as e:
        print(f"opvarmning fejlede: {type(e).__name__}", flush=True)


# --------------------------------------------------------------------------
# hjælpere
# --------------------------------------------------------------------------


# Frugt og grønt har ingen stregkode. De får en, appen selv har fundet på: 99999 og ni
# cifre. Butikkernes er 8, 12 eller 13 lange, så en scanning kan aldrig ramme en af dem.
LOES = re.compile(r"99999\d{9}")


FRUGT_DATO = dt.datetime(2000, 1, 1)        # ældre end alt andet, så de står sidst


def _er_loes(ean: str) -> bool:
    """En vare uden stregkode (0.44.0). NAVNET er hele varen: det er både det, den
    kendes på, og den tekst, allergilisten prøves på."""
    return LOES.fullmatch(ean) is not None


def _saet_loest_navn(db: Session, p: Product, navn: str) -> None:
    p.navn_manuelt = p.ingredients_text = navn
    p.ingredients_lang, p.source = "da", "manual"
    p.ingredients_hash = ingredients_hash(navn)
    db.flush()
    ix.index_product(db, p.ean, None, [], p.soegetekst)


def _active_slugs(db: Session, profile_id: int) -> list[str]:
    rows = db.execute(
        select(Allergen.slug)
        .join(ProfileAllergen, ProfileAllergen.allergen_id == Allergen.id)
        .where(ProfileAllergen.profile_id == profile_id, ProfileAllergen.active.is_(True))
    ).scalars()
    return _i_orden(rows)


def _i_orden(slugs) -> list[str]:
    """Allergenerne, som de står alle steder, se ORDEN i matcher.py. Ukendte sidst."""
    nr = {s: n for n, s in enumerate(RULES.allergens)}
    return sorted(dict.fromkeys(slugs), key=lambda s: nr.get(s, len(nr)))


def _hylde(p: Product) -> str:
    return "Frugt og grønt" if _er_loes(p.ean) else gruppe(_visningsnavn(p), _soegenoegle)


# Gælder allergien også spor? Familiens valg for hvert allergen (0.42.0), med hvor
# strengt det er. »strict« er det, appen altid har gjort: gult, og et menneske ser efter.
SPOR_VALG = {"spor_ok": 0, "strict": 1, "spor_nej": 2}


def _hus(db: Session, bruger: User | None) -> Household:
    """
    Familien bag et opslag (0.65.0). Uden login er det den første: hendes opslagsværk er åbent.
    Varer, navne, tekster og billeder er fælles; alt andet slås op med det her og aldrig med
    default_household(). tests/test_familier.py holder øje med det.
    """
    return default_household(db) if bruger is None else db.get(Household, bruger.household_id)


def _familier(db: Session, bruger: User) -> list[int]:
    """Hendes egen først, og så dem, hun også hjælper. En, der må svare, har kun sin egen."""
    andre = db.scalars(select(Medlem.household_id).where(Medlem.user_id == bruger.id, Medlem.afventer.is_not(True)).order_by(Medlem.id)).all() if bruger.role == "contributor" else []
    return list(dict.fromkeys([bruger.household_id, *andre]))


def _flyt_hjem(db: Session, u: User, andre: list[Medlem]) -> None:
    """
    Den familie, hendes konto hørte til, er færdig med hende. Så hører den til en af de andre, helst en,
    der ikke venter. Venter de alle, er kontoen lukket, til den nye familie selv åbner den.
    """
    til = next((x for x in andre if x.afventer is not True), andre[0])
    u.household_id = til.household_id
    if til.afventer is True:
        # Den, der kender koden nu, er måske ikke hende. Så åbner de kontoen, skal de også selv give et nyt login.
        u.active = False
        if u.source == "local":
            u.password_hash = None
        db.execute(delete(Telefonlogin).where(Telefonlogin.user_id == u.id))
        telefonlogin.glem(u.id)
    db.delete(til)
    # Numrene i hendes valg gælder set hjemmefra (0 var vores barn, nu er det deres): forfra, så er alle valgt.
    db.execute(delete(PersonValg).where(PersonValg.user_id == u.id))
    db.execute(delete(BeskedModtager).where(BeskedModtager.user_id == u.id))


def _er_ejer(db: Session, bruger: User | None) -> bool:
    """Den, der driver appen. Kun hun rører det, der er fælles for alle, og åbner for nye familier.
    Altid også administrator i den første familie: rettigheden følger aldrig med ud af huset."""
    return (bruger is not None and bruger.role == "admin" and bruger.ejer is not False
            and bruger.household_id == default_household(db).id)


def require_ejer(user: User = Depends(require_admin), db: Session = Depends(get_session, scope="function")) -> User:
    """Til det, der rammer alle familier: slette en vare og se på driften."""
    if not _er_ejer(db, user):
        raise HTTPException(403, "Det kan kun den, der driver appen.")
    return user


def _husets_spor_valg(db: Session, hh_id: int) -> dict[str, str]:
    prof = db.scalar(select(Profile).where(Profile.household_id == hh_id))
    return dict(db.execute(
        select(Allergen.slug, ProfileAllergen.severity)
        .join(ProfileAllergen, ProfileAllergen.allergen_id == Allergen.id)
        .where(ProfileAllergen.profile_id == prof.id)).all()) if prof else {}


def _spor_valg(db: Session, bruger: User | None) -> dict[str, str]:
    """
    Familiens valg om spor. En uden login får »se efter hver gang« for dem alle: hun kan
    have et barn, der ikke tåler spor, og skal ikke arve, at de er i orden hos os.
    """
    if bruger is None:
        return {}
    valgte = _valgte(db, bruger)
    if [p["id"] for p in valgte] == [0]:
        return _husets_spor_valg(db, bruger.household_id)
    return _strengest(valgte)


def _spor_valg_vist(db: Session, bruger: User | None, spor: str | None) -> dict[str, str]:
    """
    Til et opslag, hvor telefonen selv siger, hvilke allergener den viser. Valget af, hvem der
    tjekkes for, følger kontoen, så det kan være skiftet på en ANDEN telefon: ellers blev en
    vare grøn for den ene med den andens »spor er i orden«. Det strengeste af de to gælder.
    En ældre side sender ikke `spor`. Så er det det strengeste af alle, brugeren kan se.
    """
    valg = dict(_spor_valg(db, bruger))
    if bruger is None:
        return valg
    if spor is None:
        alle = _personer(db, bruger)
        par = [(s, p["spor"].get(s, "strict")) for p in alle for s in p["slugs"]] if len(alle) > 1 else []
    else:
        par = [(s, v) for s, _, v in (x.partition(":") for x in spor.split(",")) if s in RULES.allergens and v in SPOR_VALG]
    for s, v in par:
        valg[s] = max(valg.get(s, v), v, key=lambda x: SPOR_VALG.get(x, 1))
    return valg


def _personer(db: Session, bruger: User) -> list[dict]:
    """
    Alle, brugeren må se, i alle hendes familier. Barnet først: id 0 i hendes egen, og minus
    familiens nummer i en anden. Navnet er det, familien selv kalder det i appen, fx et forbogstav.
    """
    ud, familier = [], _familier(db, bruger)
    for hh_id in familier:
        hjemme = hh_id == bruger.household_id
        egne = db.scalars(select(Person).where(Person.household_id == hh_id).order_by(Person.id)).all()
        faelles = {"hh": hh_id, "familie": db.get(Household, hh_id).name if len(familier) > 1 else ""}
        ud.append({"id": 0 if hjemme else -hh_id, "navn": next((p.navn for p in egne if p.barnet), ""), "slugs": _husets_slugs(db, hh_id),
                   "spor": _husets_spor_valg(db, hh_id), "delt": True, **faelles})
        for p in egne:
            if not p.barnet and (p.delt or (hjemme and bruger.role in ("curator", "admin"))):
                ud.append({"id": p.id, "navn": p.navn, "slugs": _i_orden(s for s in p.allergener or {} if s in RULES.allergens),
                           "spor": dict(p.allergener or {}), "delt": p.delt, **faelles})
    return ud


def _hvem(tekst: str | None) -> frozenset[int]:
    """»0,-7«: dem, der står på telefonens skærm som valgte."""
    return frozenset(int(x) for x in (tekst or "").split(",") if re.fullmatch(r"-?\d{1,9}", x))


def _valgte(db: Session, bruger: User, ogsaa: frozenset[int] = frozenset()) -> list[dict]:
    """
    Dem, brugeren tjekker for. Aldrig ingen: så er det barnet. En hjælper tjekker for alle,
    hun må se, til hun selv vælger fra: ellers fik det andet barn en farve, der ikke er regnet
    ud for det. En forælder tjekker for barnet, til hun vælger en til.
    `ogsaa`: dem, telefonen viser. Er valget skiftet på en anden telefon, tæller begge valg.
    """
    r = db.get(PersonValg, bruger.id)
    valg = (r.valg or {}) if r else {}
    alle = _personer(db, bruger)
    hjaelper = bruger.role == "contributor"
    # En uden allergener er ikke færdig, og hendes farve ville være tom.
    return [p for p in alle if p["slugs"] and (p["id"] in ogsaa or valg.get(str(p["id"]), p["id"] == 0 or hjaelper))] or alle[:1]


def _strengest(personer: list[dict]) -> dict[str, str]:
    """Flere på én gang: det strengeste valg om spor gælder. Aldrig barnets »spor er i orden« for en anden."""
    ud: dict[str, str] = {}
    for p in personer:
        for s in p["slugs"]:
            v = p["spor"].get(s, "strict")
            ud[s] = max(ud.get(s, v), v, key=lambda x: SPOR_VALG.get(x, 1))
    return ud


# Uden det, telefonen sagde: et opslag, serveren selv laver.
EGET = object()


def _pr_familie(db: Session, bruger: User | None, slugs: list[str], spor=EGET,
                hvem: frozenset[int] = frozenset()) -> list[tuple[int, list[str], dict[str, str]]]:
    """
    Hvilke familiers svar tæller, for hvilke allergener og med hvilket valg om spor? Næsten altid
    én familie. Hjælper hun flere, bliver hvert barn KUN dømt på sin egen families svar.
    """
    if bruger is None:
        return [(FLERTAL if _flertal_gaelder(db) else default_household(db).id, slugs, {})]
    valgte = _valgte(db, bruger, hvem)
    familier = list(dict.fromkeys(p["hh"] for p in valgte))
    if len(familier) == 1:
        return [(familier[0], slugs, _spor_valg(db, bruger) if spor is EGET else _spor_valg_vist(db, bruger, spor))]
    # Siger telefonen noget andet end kontoen, er valget skiftet et andet sted: så det strengeste for alle.
    samlet = _strengest(valgte)
    vist = samlet if spor is EGET else _spor_valg_vist(db, bruger, spor)
    stramt = vist if spor is None or any(vist.get(s) != samlet.get(s) for s in samlet) else {}
    ud, rest = [], set(slugs)
    for hh_id in familier:
        valg = _strengest([p for p in valgte if p["hh"] == hh_id])
        rest -= set(valg)
        ud.append((hh_id, list(valg), {s: max(v, stramt.get(s, v), key=lambda x: SPOR_VALG.get(x, 1)) for s, v in valg.items()}))
    if rest:        # spurgt om, men ikke på nogens liste nu: må ikke forsvinde stille
        ud[0] = (ud[0][0], ud[0][1] + sorted(rest), ud[0][2])
    return [(h, _i_orden(sl), v) for h, sl, v in ud]


def _samlet_dom(db: Session, p: Product, familier: list[tuple[int, list[str], dict]], domme: dict[int, dict] | None = None):
    """_verdict_rows() for hver familie, og det værste for hvert allergen. Samme fire svar."""
    if familier[0][0] == FLERTAL:
        return _flertal_rows(db, p, familier[0][1])
    svar = [_verdict_rows(db, h, p, sl, None if domme is None else domme.get(h, {}), v) for h, sl, v in familier]
    if len(svar) == 1:
        return svar[0]
    slemt = {State.CONTAINS.value: 0, State.TRACE_RISK.value: 1, State.UNKNOWN.value: 2, State.FREE.value: 3}
    vist = next((s[3] for s in svar if s[3] != p.ingredients_text), svar[0][3])
    bedst: dict[str, tuple] = {}
    for rows, verdicts, _, tekst in svar:
        for row, dom in zip(rows, verdicts):
            if tekst != vist:       # fundet i en anden tekst end den viste: ordet, men ikke stedet
                row["evidence"] = [{**e, "start": None, "end": None} for e in row["evidence"] or []]
            if (gl := bedst.get(row["slug"])) is None or slemt[row["state"]] < slemt[gl[0]["state"]]:
                bedst[row["slug"]] = (row, dom)
    orden = _i_orden(bedst)
    return [bedst[s][0] for s in orden], [bedst[s][1] for s in orden], list(dict.fromkeys(x for s in svar for x in s[2])), vist


def _domme(db: Session, familier, eans: list[str] | None = None) -> dict[int, dict[str, dict]]:
    """{familie: {stregkode: {slug: Verdict}}} i ét opslag."""
    ud: dict[int, dict[str, dict]] = {h: {} for h in familier}
    q = select(Verdict, Allergen.slug).join(Allergen, Allergen.id == Verdict.allergen_id).where(Verdict.household_id.in_(list(ud)))
    for v, slug in db.execute(q if eans is None else q.where(Verdict.product_ean.in_(eans))):
        ud[v.household_id].setdefault(v.product_ean, {})[slug] = v
    return ud


def _gentjek_i(db: Session, familier, bruger: User | None, ean: str | None = None) -> dict[str, list[dict]]:
    ud: dict[str, list[dict]] = {}
    for h in familier:
        for e, g in _gentjek(db, h, bruger, ean).items():
            ud.setdefault(e, []).extend(g)
    return ud


def _brugers_slugs(db: Session, bruger: User) -> list[str]:
    return _i_orden(s for p in _valgte(db, bruger) for s in p["slugs"])


def _nyt_saet(db: Session, bruger: User | None, slugs: list[str]) -> bool:
    """
    Tjekker familien for noget, telefonen ikke spurgte om? Så er der slået en allergi til, mens appen stod åben, og
    svaret er grønt for det gamle sæt. Siden henter det nye og spørger igen, før den viser en farve (0.73.0).
    """
    return bruger is not None and not set(_brugers_slugs(db, bruger)) <= set(slugs)


def _farve_pr_person(db: Session, p: Product, domme: dict[int, dict], bruger: User | None,
                     hvem: frozenset[int] = frozenset()) -> list[dict]:
    """En farve til hver, når der tjekkes for andre end barnet. Hver med sin egen families svar og valg om spor."""
    valgte = _valgte(db, bruger, hvem) if bruger is not None else []
    if [v["id"] for v in valgte] in ([], [0]):
        return []
    ud = []
    for v in valgte:
        rows, verdicts, _, _ = _verdict_rows(db, v["hh"], p, v["slugs"], domme.get(v["hh"], {}), v["spor"])
        ud.append({"id": v["id"], "navn": v["navn"], "familie": v["familie"], "result": aggregate(verdicts),
                   "problemer": [r["name"] for r in rows if r["state"] == "contains"],
                   "tjek": [r["name"] for r in rows if r["state"] not in ("contains", "free")]})
    return ud


def _doem(slug: str, tekst: str | None, valg: dict[str, str], tags=(), spor_tags=(), **kw):
    """Motorens dom, med familiens valg om spor lagt til. Den kan stadig aldrig blive fri."""
    c = RULES.evaluate(slug, tekst, tags, spor_tags, spor=valg.get(slug) != "spor_ok", **kw)
    if valg.get(slug) == "spor_nej" and c.basis in _NAVNGIVNE_SPOR:
        c.state = State.CONTAINS
    return c


@lru_cache(maxsize=8192)
def _spor_i(slug: str, tekst: str) -> bool:
    return RULES.naevner_spor(slug, tekst)


def _naevner_spor(slug: str, p: Product) -> bool:
    return (RULES.allergens[slug]["meta"].get("off_tag") or "-") in (p.off_trace_tags or []) or any(
        _spor_i(slug, t) for t in {p.ingredients_text, p.off_liste} if t)


def _spor_vejer(v: Verdict, slug: str, p: Product, valg: dict[str, str]) -> bool:
    """
    Er »fri« svaret, da spor talte MINDRE end nu, og nævner pakken spor? Så er det nye
    spørgsmål ikke besvaret. Ellers blev en vare med »kan indeholde spor af jordnødder«
    stående som sikker, efter at familien havde sagt, at spor er et nej.

    Blev »fri« svaret, mens spor var i orden, spørges der altid igen: hun kan have læst
    sporet på PAKKEN og med rette sagt fri, uden at det står i appens tekst.
    """
    return (v.state == State.FREE.value and slug in RULES.allergens
            and SPOR_VALG.get(valg.get(slug), 1) > SPOR_VALG.get(v.spor_valg, 1)
            and (v.spor_valg == "spor_ok" or _naevner_spor(slug, p)))


def _queue(db: Session, hh_id: int, ean: str, reason: str) -> None:
    """
    Læg varen i bekræftelseskøen, eller genåbn den post der allerede er der.

    Unique-constrainten på ReviewItem er (husstand, EAN) UANSET status.
    Ledte vi kun efter en "pending" post, ville en vare, køen én gang har
    lukket, give en dublet — og dermed 500 på hver eneste scanning af
    netop de varer, familien har gjort arbejdet på. Køen er ét sæt af
    åbne poster pr. vare, ikke en historik.
    """
    item = db.scalar(
        select(ReviewItem).where(
            ReviewItem.household_id == hh_id,
            ReviewItem.product_ean == ean,
        )
    )
    if item is None:
        # Naiv UTC, sat her og ikke af kolonnens default: den er tidszone-
        # bærende, og Postgres omregner den til containerens lokale tid, når
        # den lægges i en kolonne uden zone — en time forkert om vinteren.
        db.add(ReviewItem(household_id=hh_id, product_ean=ean, reason=reason,
                          created_at=now().replace(tzinfo=None)))
    elif item.status == "pending" and reason == "nyt_foto":
        item.reason = reason
    elif item.status != "pending":
        item.status = "pending"
        item.reason = reason
        item.resolved_at = None
        # created_at bevares med vilje: /api/queue sorterer på den, og en
        # vare, der køes igen ved hver scanning, ville ellers hoppe til
        # toppen hver gang og skubbe det ægte nye ned.


def _visningsnavn(p: Product) -> str | None:
    """
    Navnet, et menneske skal se — familiens eget (`navn_manuelt`), hvis de
    har skrevet ét, ellers Open Food Facts' (`name`). Bruges alle steder,
    en vares navn vises: `navn_manuelt` skal vinde for evigt, også efter
    at OFF senere lærer varen at kende og udfylder `name` (se
    _ensure_product(), som aldrig rører `navn_manuelt`).

    Selve reglen ligger på modellen (`Product.visningsnavn`), så den ikke
    kan glemmes igen ét sted, mens den huskes et andet — se
    `app/ingredients.py:filter_products()`, som brugte `p.name` rå.
    """
    return p.visningsnavn


def _soegenoegle(s: str | None) -> str:
    """
    Søgenøgle, hvor de danske stavemåder falder sammen: 'pålæg', 'paalaeg'
    og 'palaeg' bliver alle til 'palag'. `fold` alene er ikke nok — den
    laver å til aa, og den, der taster på en telefon i en butik, skriver
    lige så tit ét a. Overinklusion er fint her; det er filterlaget, ikke
    en dom.
    """
    t = fold((s or "").lower())
    for dobbelt, enkelt in (("aa", "a"), ("ae", "a"), ("oe", "o")):
        t = t.replace(dobbelt, enkelt)
    return t


_OGSAA = {_soegenoegle(k): tuple(map(_soegenoegle, v)) for k, v in OGSAA.items()}


def _butiksord(x: str, butikker_: list[str] | tuple) -> bool:
    """Er `x` en butik? Forrest i navnet, eller et langt stykke af det (»brugsen«). Ellers fandt »ost« alt fra Helsekost og »rug« alt fra SuperBrugsen."""
    for b in butikker_:
        ordene = re.findall(r"[^\W_]+", _soegenoegle(b))
        if len(x) > 2 and any(o.startswith(x) or (len(x) > 4 and x in o) for o in [*ordene, "".join(ordene)]):
            return True
    return False


def _navnetraef(q: str, *dele: str | None, butikker_: list[str] | tuple = ()) -> int:
    """
    Rammer søgningen varens navn og mærke? 2: ordene står der selv. 1: et andet
    ord for det samme gør (»smør« → »margarine«, se soegeord.py). 0: nej.

    Alle ord skal ramme, men rækkefølgen er lige meget. Ét og to bogstaver
    (»is«, »te«) tæller kun forrest i et ord: ellers er Digestive en is.
    """
    navn = " ".join(_soegenoegle(d) for d in dele if d)
    ordene = re.findall(r"[^\W_]+", navn)
    led = re.findall(r"[^\W_]+", _soegenoegle(q))
    if not led:
        return 0
    # »havredrik« skal finde »Havre Drik«, og omvendt.
    hele, samlet = "".join(led), "".join(ordene)
    if len(hele) >= 5 and hele in samlet:
        return 2
    traef = 2
    for x in led:
        if x in navn if len(x) > 2 else any(o.startswith(x) for o in ordene):
            continue
        if _butiksord(x, butikker_):
            continue
        # Lange ord må stå bagest i et sammensat (»solsikkemargarine«) eller være
        # delt i to (»havre drik«). Korte ikke: »laks« ville ramme for meget.
        if not any(a in samlet if len(a) > 4 else any(o.startswith(a) for o in ordene)
                   for a in _OGSAA.get(x, ())):
            return 0
        traef = 1
    return traef


# Hvor slemt er det, der står NAVNGIVET om allergenet? Kun det kan få et
# menneskes dom til at vige. De vage træf (TEXT_MAYBE: »emulgator«,
# »naturligt aroma«; TRACE_UNSPECIFIED: »kan indeholde spor af allergener«)
# er med vilje ikke med: de står på hver anden vare, og målt på familiens
# egne tog de det grønne fra 2 ud af 7 uden grund.
_NAVNGIVNE_SPOR = {Basis.TRACE_STATEMENT, Basis.OFF_TRACE_TAG}
_ALVOR = {State.CONTAINS.value: 2, State.TRACE_RISK.value: 1}


def _navngivet(slug: str, tekst: str | None, tags=(), spor_tags=(), spor: bool = True) -> int:
    c = RULES.evaluate(slug, tekst, tags, spor_tags, spor=spor)
    if c.state == State.CONTAINS:
        return 2
    return 1 if c.basis in _NAVNGIVNE_SPOR or RULES.skal_ses_efter(slug, tekst) else 0


def _maerket(slug: str, tags, spor_tags, spor: bool = True) -> int:
    """Kun OFF's mærker. Teksten er en streg, fordi motoren slet ikke ser på
    spormærker, når der ingen tekst er."""
    return _navngivet(slug, "-", tags, spor_tags, spor)


def _aftryk(p: Product) -> str:
    """Hvad OFF siger om varen lige nu. Scan sender det med, og confirm() får
    det igen: har OFF sagt noget nyt imens, har mennesket ikke set det."""
    return ingredients_hash("|".join(
        [p.off_liste or "", *sorted(p.off_allergen_tags or []), "/",
         *sorted(p.off_trace_tags or [])]))


def _foraeldet(v: Verdict, slug: str, product: Product, valg: dict[str, str]) -> bool:
    """
    Skal et menneskes dom vige?

    Familiens beslutning (0.27.1): en ændret liste alene tager IKKE det
    grønne væk — næsten alle ændringer er ordlyd, og at bekræfte forfra
    kostede mere, end det fangede. Et nyt allergen i sættet kræver stadig
    svar, for det har ingen dom. Undtagelsen er en liste, der NÆVNER
    allergenet værre, end mennesket sagde.

    `v.modsagt` er hukommelsen: sat af _hold_op_mod_off(), og kun confirm()
    rydder den. Uden den gav en senere, uskyldig liste det grønne tilbage,
    uden at noget menneske havde set efter. Resten fanger rækker fra før
    0.27.1 og en tekst, der er tastet om uden at tage stilling til alt.
    """
    if v.modsagt:
        return True
    if v.ingredients_hash == product.ingredients_hash:
        return False
    if slug not in RULES.allergens:
        return True          # reglen er væk, så ingen kan efterprøve dommen
    fundet = _navngivet(slug, product.ingredients_text,
                        product.off_allergen_tags, product.off_trace_tags,
                        valg.get(slug) != "spor_ok")
    return fundet > _ALVOR.get(v.state, 0)


def _gentjek(db: Session, hh_id: int, bruger: User | None, ean: str | None = None) -> dict[str, list[dict]]:
    """Hvem har bedt om et gentjek af hvad, ældste først. Kun til dem, der er logget ind."""
    if bruger is None:
        return {}
    q = select(Gentjek, User.name).join(User, User.id == Gentjek.fra_user_id).where(Gentjek.household_id == hh_id)
    ud: dict[str, list[dict]] = {}
    for g, navn in db.execute((q.where(Gentjek.product_ean == ean) if ean else q).order_by(Gentjek.id)):
        ud.setdefault(g.product_ean, []).append({
            "id": g.id, "af": navn, "tekst": g.tekst, "mig": g.fra_user_id == bruger.id,
            "at": g.created_at.isoformat(timespec="seconds") + "Z"})
    return ud


def _luk_gentjek(db: Session, hh_id: int, ean: str, til: int | None) -> bool:
    """Kun dem, hun havde foran sig (`til`): et, der kom imens, har ingen set."""
    return bool(til and db.execute(delete(Gentjek).where(
        Gentjek.household_id == hh_id, Gentjek.product_ean == ean, Gentjek.id <= til)).rowcount)


def _log(db: Session, hh_id: int, ean: str, bruger: User, art: str, aendringer: dict | None = None,
         tekst: str | None = None) -> None:
    db.add(Svarlog(household_id=hh_id, product_ean=ean, af=(bruger.name or "")[:120], at=now().replace(tzinfo=None),
                   art=art, aendringer=aendringer or {}, tekst=tekst))


def _svar_fra_foer(db: Session, hh_id: int, ean: str) -> list[tuple[dt.datetime, str, dict]]:
    """Svar givet før 0.61.0, som loggen ikke har: (hvornår, hvem, {slug: [None, svar]}), ældste først."""
    kendt = {s for a in db.scalars(select(Svarlog.aendringer).where(
        Svarlog.household_id == hh_id, Svarlog.product_ean == ean)) for s in (a or {})}
    gamle: dict[tuple, dict] = {}
    for v, slug in db.execute(select(Verdict, Allergen.slug).join(Allergen, Allergen.id == Verdict.allergen_id).where(
            Verdict.household_id == hh_id, Verdict.product_ean == ean, Verdict.basis == Basis.MANUAL.value)):
        if slug not in kendt:
            gamle.setdefault((v.decided_at.replace(microsecond=0), v.decided_by or ""), {})[slug] = [None, v.state]
    return [(at, af, a) for (at, af), a in sorted(gamle.items(), key=lambda r: r[0])]


def _manuelle(db: Session, hh_id: int, ean: str) -> dict[str, str]:
    db.flush()
    return {slug: s for s, slug in db.execute(
        select(Verdict.state, Allergen.slug).join(Allergen, Allergen.id == Verdict.allergen_id)
        .where(Verdict.household_id == hh_id, Verdict.product_ean == ean, Verdict.basis == Basis.MANUAL.value))}


@app.get("/api/products/{ean}/historik")
def historik(ean: str, user: User = Depends(require_user), db: Session = Depends(get_session, scope="function")):
    """Hvem svarede hvad, nyeste først. Fra før 0.61.0 kendes kun det seneste svar på hvert allergen."""
    ean = "".join(ch for ch in ean if ch.isdigit())
    # En liste, der ikke er delt, må en hjælper ikke kunne læse ud af svarene.
    familier = _familier(db, user)
    alle = _personer(db, user) if user.role == "contributor" else []

    def raekke(h, art, af, at, aendringer, tekst=None):
        maa = {s for p in alle if p["hh"] == h for s in p["slugs"]} if user.role == "contributor" else None
        return {"familie": db.get(Household, h).name if len(familier) > 1 else "", "art": art, "af": af, "at": at.isoformat(timespec="seconds") + "Z", "tekst": tekst,
                "aendringer": [{"navn": RULES.allergens[s]["meta"]["name_da"], "foer": aendringer[s][0], "efter": aendringer[s][1]}
                               for s in _i_orden(aendringer) if s in RULES.allergens and (maa is None or s in maa)]}
    ud = []
    for h in familier:
        ud += [raekke(h, r.art, r.af, r.at, r.aendringer or {}, r.tekst) for r in db.scalars(
            select(Svarlog).where(Svarlog.household_id == h, Svarlog.product_ean == ean).order_by(Svarlog.id.desc()).limit(100))]
        ud += [raekke(h, "svar", af, at, a) for at, af, a in reversed(_svar_fra_foer(db, h, ean))]
    ud = [r for r in ud if r["art"] != "svar" or r["aendringer"]]
    return {"historik": sorted(ud, key=lambda r: r["at"], reverse=True)}


@app.get("/api/products/{ean}/i-stedet")
def i_stedet(ean: str, allergens: str, spor: str | None = Query(None, max_length=2000), hvem: str | None = Query(None, max_length=200), bruger: User | None = Depends(current_user),
             db: Session = Depends(get_session, scope="function")):
    """
    »Hvad kan vi købe i stedet?« Op til tre varer, der ER sikre for de samme allergier, fra den
    samme hylde: helst af samme slags (margarine for smør). Farven er regnet ud som alle andre
    steder; her vælges der kun. En, nogen er uenig i, eller hvis opskrift er ændret, foreslås ikke.
    """
    slugs = _i_orden(s for s in (t.strip() for t in allergens.split(",")) if s in RULES.allergens)
    if not slugs:
        raise HTTPException(400, "ingen gyldige allergener angivet")
    ean = "".join(ch for ch in ean if ch.isdigit())
    p = db.get(Product, ean)
    if p is None or _er_loes(ean):
        return {"gruppe": None, "samme": False, "varer": []}
    hylde, ord_ = slags(_visningsnavn(p), _soegenoegle)
    if hylde == ANDET:
        return {"gruppe": None, "samme": False, "varer": []}
    familier = [h for h, _, _ in _pr_familie(db, bruger, slugs, hvem=_hvem(hvem))]
    uenige = set(db.scalars(select(Gentjek.product_ean) if familier == [FLERTAL] else select(Gentjek.product_ean).where(Gentjek.household_id.in_(familier))))
    sikre = [v for v in _soeg(db, bruger, slugs, status="safe", gruppe_=hylde, spor=spor, hvem=_hvem(hvem))["varer"]
             if v["ean"] not in uenige | {ean} and not v["stale"] and not v["uenig"] and not v["loes"] and v["navn"] != "Uden navn"]
    traef = {v["ean"]: _navnetraef(ord_, v["navn"], v["maerke"]) for v in sikre}
    samme = [v for v in sikre if traef[v["ean"]]]
    valgt = sorted(samme or sikre, key=lambda v: (-traef[v["ean"]], v["mini_url"] is None, v["navn"].lower()))[:3]
    return {"gruppe": hylde, "samme": bool(samme),
            "varer": [{n: v[n] for n in ("ean", "navn", "maerke", "mini_url")} for v in valgt]}


class GentjekIn(BaseModel):
    tekst: str = Field(default="", max_length=200)
    person: int | None = None       # hjælper hun flere familier: hvis svar er hun uenig i?


@app.post("/api/products/{ean}/gentjek")
def bed_om_gentjek(ean: str, body: GentjekIn, user: User = Depends(require_user),
                   db: Session = Depends(get_session, scope="function")):
    """
    »Jeg er uenig i svaret.« Alle med login, også dagplejeren, der står med pakken. Svaret og
    farven ændres IKKE: det kan kun et menneske, der må svare. Men det siges på varen, den
    kommer øverst på »Mangler svar«, og de andre får besked.
    """
    ean = "".join(ch for ch in ean if ch.isdigit())
    if db.get(Product, ean, with_for_update=True) is None:
        raise HTTPException(404, "varen findes ikke")
    valgte = [p for p in _valgte(db, user) if body.person is None or p["id"] == body.person]
    svaret = [h for h in dict.fromkeys(p["hh"] for p in valgte) if db.scalar(select(Verdict.id).where(
        Verdict.household_id == h, Verdict.product_ean == ean, Verdict.basis == Basis.MANUAL.value).limit(1))]
    if not svaret:
        raise HTTPException(409, "Varen er ikke besvaret endnu. Den står allerede på »Mangler svar«.")
    if len(svaret) > 1:         # aldrig et gæt: den forkerte familie ville få spørgsmålet
        raise HTTPException(422, "Vælg, hvem det gælder.")
    hh = db.get(Household, svaret[0])
    tekst = " ".join("".join(c if c.isprintable() else " " for c in body.tekst).split()) or None
    # Skriver hun igen, er det et nyt spørgsmål: en ny række, så et svar på det gamle ikke lukker det.
    db.execute(delete(Gentjek).where(Gentjek.household_id == hh.id, Gentjek.product_ean == ean,
                                     Gentjek.fra_user_id == user.id))
    db.flush()
    db.add(Gentjek(household_id=hh.id, product_ean=ean, fra_user_id=user.id, tekst=tekst,
                   created_at=now().replace(tzinfo=None)))
    besked.varsl(db, hh.id, ean, user)
    _log(db, hh.id, ean, user, "gentjek", tekst=tekst)
    db.commit()
    return {"ok": True, "gentjek": _gentjek_i(db, _familier(db, user), user, ean).get(ean, [])}


@app.delete("/api/products/{ean}/gentjek")
def luk_gentjek(ean: str, til: int = Query(0, ge=0, le=2**31 - 1), user: User = Depends(require_user),
                db: Session = Depends(get_session, scope="function")):
    """»Svaret er rigtigt« fra en, der må svare. Alle andre kan kun trække deres eget tilbage."""
    ean = "".join(ch for ch in ean if ch.isdigit())
    hh = _hus(db, user)
    if user.role in ("curator", "admin") and til:
        if mangler_telefonlogin(db, user):
            raise HTTPException(403, "Slå telefonens login til under Indstillinger først. Det skal alle forældre have nu.")
        if _luk_gentjek(db, hh.id, ean, til):
            _log(db, hh.id, ean, user, "gentjek_ok")
    else:
        for h in _familier(db, user):
            if db.execute(delete(Gentjek).where(Gentjek.household_id == h, Gentjek.product_ean == ean,
                                                Gentjek.fra_user_id == user.id)).rowcount:
                _log(db, h, ean, user, "gentjek_trukket")
    db.commit()
    return {"ok": True, "gentjek": _gentjek_i(db, _familier(db, user), user, ean).get(ean, [])}


def _hent_deklarationer(db: Session) -> None:
    """Alle billeder af ingredienser på én gang, til en liste. Se _nyt_paa_billedet()."""
    ud: dict[str, list] = {}
    for ean, fil, at in db.execute(select(ProductPhoto.product_ean, ProductPhoto.fil, ProductPhoto.taget_at).where(ProductPhoto.slags == "deklaration")):
        ud.setdefault(ean, []).append((fil, at))
    db.info["deklarationer"] = ud


def _slip_listen(db: Session) -> None:
    """Et svar eller et billede gemt bagefter skal ses."""
    db.info.pop("andres", None)
    db.info.pop("deklarationer", None)


def _nyt_paa_billedet(db: Session | None, p: Product, slug: str, v: Verdict, valg: dict[str, str]):
    """
    Nævner et billede, der er NYERE end svaret »fri«, allergenet? Så gælder det grønne ikke, før et menneske har svaret
    igen (familiens beslutning 1. januar 2027). Gul og ikke rød: billedet er læst af en maskine.

    Kun det nye tæller: stod de samme ord i den tekst, der blev svaret ud fra, er der taget stilling til dem.
    Der ventes aldrig: er billedet ikke læst endnu, er det bestilt, og så gælder svaret så længe.
    """
    if db is None or v.state != State.FREE.value or v.basis != Basis.MANUAL.value or slug not in RULES.allergens or _er_loes(p.ean):
        return None
    if "deklarationer" in db.info:
        fotos = db.info["deklarationer"].get(p.ean, ())
    else:
        fotos = db.execute(select(ProductPhoto.fil, ProductPhoto.taget_at).where(
            ProductPhoto.product_ean == p.ean, ProductPhoto.slags == "deklaration")).all()
    nyere = [fil for fil, at in fotos if at > v.decided_at]
    if not nyere:
        return None
    from .ocr_klient import gemt_tekst

    def dom(tekst: str | None, ocr: bool):
        c = _doem(slug, tekst, valg, ocr=ocr)
        return c if c.state == State.CONTAINS or c.basis in _NAVNGIVNE_SPOR else None
    sete = [c for ocr in (False, True) if (c := dom(p.ingredients_text, ocr))] if v.ingredients_hash == p.ingredients_hash else []
    mappe = _billedmappe()
    for fil in nyere:
        if (tekst := gemt_tekst(mappe / fil)) is None or (c := dom(tekst, True)) is None:
            continue
        ord_ = {h.pattern for h in c.hits}
        if any(s.basis == c.basis and ord_ <= {h.pattern for h in s.hits} for s in sete):
            continue
        for h in c.hits:
            h.start = h.end = None      # fundet på billedet, ikke i den viste tekst
        c.state, c.basis = State.TRACE_RISK, Basis.NYT_BILLEDE
        return c
    return None


SAMLET = "samlet"       # Verdict.note: svaret fri i flok, uden at nogen så på netop den vares billede


def _billedet_naevner(db: Session, ean: str, familier: list[tuple[list[str], dict]]) -> list[str]:
    """
    Det, billeder af ingredienserne nævner, og som ingen har svaret på siden (0.73.0). Er der svaret »fri« før billedet,
    bliver varen gul, se _nyt_paa_billedet(). Er der slet ikke svaret, er farven den samme: et billede er ikke et svar. Men appen må ikke sige »fandt ingenting« eller kun »Sikker« om noget, den selv har læst.
    Der ventes aldrig: er billedet ikke læst endnu, er det bestilt. `familier`: hver families allergener og svar. En
    familie, der ikke tjekker for det, mangler heller ikke et svar om det.
    """
    from .ocr_klient import gemt_laesning
    ud, mappe = set(), _billedmappe()
    for f in db.scalars(select(ProductPhoto).where(ProductPhoto.product_ean == ean, ProductPhoto.slags == "deklaration")):
        aabne = list(dict.fromkeys(s for slugs, d in familier for s in slugs if s not in ud and (
            (v := d.get(s)) is None or v.basis != Basis.MANUAL.value or (v.state == State.FREE.value and f.taget_at > v.decided_at))))
        hvad, laest = gemt_laesning(mappe / f.fil) if aabne else ("", None)
        if hvad == "læst":
            ud |= {s for s in aabne if RULES.evaluate(s, laest.get("text") or "", ocr=True).state == State.CONTAINS}
    return [RULES.allergens[s]["meta"]["name_da"] for s in _i_orden(ud)]


def _hos_jer(domme: dict, fotos: dict, bruger: User | None) -> dict:
    """
    Er varen allerede tilføjet? Det er det første, man vil vide, når man står
    med pakken: skal jeg tilføje den, eller har vi den? At en vare er slået op
    før, tæller ikke; det gør en bekræftelse eller et billede.

    Hvem og hvornår er kun til familien, som ved billederne.
    """
    manuelle = [v for v in domme.values() if v.basis == Basis.MANUAL.value]
    ud = {"tilfoejet": bool(manuelle or fotos), "bekraeftet": bool(manuelle)}
    if manuelle and _foto_familie(bruger):
        sidst = max(manuelle, key=lambda v: v.decided_at)
        ud |= {"af": sidst.decided_by, "at": sidst.decided_at.isoformat(timespec="seconds") + "Z"}
        # Hvert svars egen tid (0.71.0), se svaretMedBilledet() i index.html. Et svar givet i flok er ikke med:
        # ingen har set på billedet, så læses det bedre siden, skal der spørges.
        tider: dict[str, list] = {}
        for (_, slug), v in domme.items():
            if v.basis == Basis.MANUAL.value:
                tider.setdefault(slug, []).append(v)
        ud["svaret"] = {s: min(v.decided_at for v in vs).isoformat(timespec="seconds") + "Z" for s, vs in tider.items() if all(v.note != SAMLET for v in vs)}
        # Kun et vink; det grønne bliver stående, til et menneske har set efter.
        ud["nyt_foto"] = fotos.get("deklaration", {}).get("taget_at", "") > ud["at"]
    return ud


def _hold_op_mod_off(domme: list, p: Product, ny: str | None, tags, spor_tags, valg: dict[str, str]) -> None:
    """
    Mærk de domme, OFF's nye oplysninger modsiger. Kaldes FØR `p` får dem.

    Kun det NYE tæller: har OFF sagt det samme hele tiden, har mennesket
    taget stilling med det foran sig, og så skal det ikke komme igen hver
    14. dag. Tekst og mærker prøves hver for sig — OFF kan tilføje »mælk«
    som mærke uden at røre teksten, og et mærke, der er afvist, skal ikke
    komme igen, fordi ordlyden ændres.

    `modsagt IS NULL` er en dom fra før 0.27.1. Dér kan et mærke være kommet
    til efter bekræftelsen uden at blive sagt, så det tæller som nyt én gang.
    """
    foer = p.off_liste or p.ingredients_text
    ny_tekst = bool(ny) and ingredients_hash(ny) != ingredients_hash(foer)
    for v, slug in domme:
        if slug not in RULES.allergens:
            continue
        if _foraeldet(v, slug, p, valg):
            v.modsagt = True
            continue
        spor = valg.get(slug) != "spor_ok"
        if not spor and v.state == State.FREE.value and (
                _navngivet(slug, ny) or _maerket(slug, tags, spor_tags)):
            # Et nyt spor tæller ikke nu, men svaret kan ikke bruges, hvis det senere gør.
            v.spor_valg = "spor_ok"
        fundet = _navngivet(slug, ny, spor=spor) if ny_tekst else 0
        maerke = _maerket(slug, tags, spor_tags, spor)
        if v.modsagt is None or maerke > _maerket(
                slug, p.off_allergen_tags, p.off_trace_tags, spor):
            fundet = max(fundet, maerke)
        v.modsagt = fundet > _ALVOR.get(v.state, 0)


# ---------- andre familiers svar (0.67.0) ----------
# De gør aldrig noget grønt og aldrig noget rødt. »Indeholder« gør en ubesvaret vare gul med det
# samme: et forkert nej er til besvær, et overset er farligt. »Fri« er kun et forslag, som et
# menneske i familien selv skal sige ja til.

def _hent_andres(db: Session) -> None:
    """Alle på én gang, til en liste. Ellers blev det ét opslag pr. vare."""
    _hent_deklarationer(db)
    if db.scalar(select(func.count()).select_from(Household)) < 2:
        db.info["andres"] = {}
        return
    ud: dict[str, list] = {}
    for v, slug in db.execute(select(Verdict, Allergen.slug).join(Allergen, Allergen.id == Verdict.allergen_id)
                              .where(Verdict.basis == Basis.MANUAL.value)):
        ud.setdefault(v.product_ean, []).append((v, slug))
    db.info["andres"] = ud


def _andres(db: Session | None, hh_id: int, p: Product, slugs: list[str], valg: dict[str, str]) -> dict[str, str]:
    """{slug: "contains" | "free"} for det, en anden familie har svaret på NETOP den her opskrift."""
    if db is None or not slugs:
        return {}
    if "andres" in db.info:
        svar = db.info["andres"].get(p.ean, [])
    else:
        svar = db.execute(select(Verdict, Allergen.slug).join(Allergen, Allergen.id == Verdict.allergen_id).where(
            Verdict.product_ean == p.ean, Verdict.household_id != hh_id, Verdict.basis == Basis.MANUAL.value, Allergen.slug.in_(slugs))).all()
    ud: dict[str, str] = {}
    for v, slug in svar:
        if v.household_id == hh_id or slug not in slugs or v.modsagt or v.ingredients_hash != p.ingredients_hash:
            continue
        if v.state == State.CONTAINS.value:
            # Rød hos dem, kun fordi spor er et nej dér. Er spor i orden her, er det ikke en advarsel.
            if v.spor_valg == "spor_nej" and valg.get(slug) == "spor_ok" and _naevner_spor(slug, p):
                continue
            ud[slug] = "contains"
        elif v.state == State.FREE.value and _nyt_paa_billedet(db, p, slug, v, valg) is None:
            ud.setdefault(slug, "free")
    return ud


# ---------- uden login: flertallet giver farven (0.69.0) ----------
# Familiens beslutning 31. december 2026. Kun mennesker stemmer, én stemme pr. familie og allergen, og
# kun om den opskrift, varen har NU. Ubesvaret tæller ikke. Står det lige, er den gul. Er nogen uenige,
# følger tallene med, så det kan stå på varen. Begynder ved tre familier: med to kunne en fremmed regne
# ud, hvad det andet barn ikke tåler. Til da er det den første families svar, som før.
FLERTAL_FRA = 3
FLERTAL = 0         # står som familiens nummer i _pr_familie() og _samlet_dom()


def _flertal_gaelder(db: Session) -> bool:
    if "flertal" not in db.info:
        db.info["flertal"] = (db.scalar(select(func.count(func.distinct(Verdict.household_id))).where(Verdict.basis == Basis.MANUAL.value)) or 0) >= FLERTAL_FRA
    return db.info["flertal"]


def _stemmer(db: Session, p: Product, slugs: list[str]) -> dict[str, dict[str, int]]:
    """{slug: {"fri": 3, "indeholder": 1, "spor": 0}} for dem, nogen har svaret på."""
    if "andres" in db.info:
        svar = db.info["andres"].get(p.ean, [])
    else:
        svar = db.execute(select(Verdict, Allergen.slug).join(Allergen, Allergen.id == Verdict.allergen_id).where(
            Verdict.product_ean == p.ean, Verdict.basis == Basis.MANUAL.value, Allergen.slug.in_(slugs))).all()
    ud: dict[str, dict[str, int]] = {}
    for v, slug in svar:
        if slug not in slugs or v.modsagt or v.ingredients_hash != p.ingredients_hash:
            continue
        if v.state == State.FREE.value:
            # Svaret, mens spor var i orden, siger ikke noget til en, der ikke tåler spor. Se _spor_vejer().
            if v.spor_valg == "spor_ok" or _nyt_paa_billedet(db, p, slug, v, {}) is not None:
                continue
            hvad = "fri"
        elif v.state == State.TRACE_RISK.value:
            hvad = "spor"
        elif v.state == State.CONTAINS.value:
            hvad = "spor" if v.spor_valg == "spor_nej" and _naevner_spor(slug, p) else "indeholder"
        else:
            continue
        ud.setdefault(slug, {"fri": 0, "indeholder": 0, "spor": 0})[hvad] += 1
    return ud


def _flertal_rows(db: Session, p: Product, slugs: list[str]):
    """Som _verdict_rows(): det, appen selv læser, og flertallets svar, hvor nogen har svaret."""
    rows, verdicts, stale, vist = _verdict_rows(db, FLERTAL, p, slugs, {}, {}, stemmer=True)
    stemmer = _stemmer(db, p, slugs)
    for row, dom in zip(rows, verdicts):
        if not (st := stemmer.get(row["slug"])):
            continue
        # »Fri« kun, når flere siger fri end alle de andre TILSAMMEN: to mod én »indeholder« og én »spor« står lige.
        flest = ("fri" if st["fri"] > st["indeholder"] + st["spor"] else "indeholder" if st["indeholder"] > max(st["fri"], st["spor"])
                 else "spor")         # lige: gul
        # Står det i listen, som appen læser den, skal det også siges på en grøn.
        laest = dom.state.value if flest == "fri" and dom.state in (State.CONTAINS, State.TRACE_RISK) else None
        dom.state = {"fri": State.FREE, "indeholder": State.CONTAINS, "spor": State.TRACE_RISK}[flest]
        dom.basis = Basis.FLERTAL
        row.update(state=dom.state.value, basis=dom.basis.value, evidence=[], maerket=False, stemmer=st, laest=laest)
    return rows, verdicts, stale, vist


def _er_uenige(rows: list[dict]) -> bool:
    """Grøn, men ikke alle er enige: nogen har svaret noget andet, eller appen læser det i listen."""
    return any(r["state"] == State.FREE.value and (st := r.get("stemmer")) and (st["indeholder"] or st["spor"] or r["laest"]) for r in rows)


def _verdict_rows(
    db: Session,
    hh_id: int,
    product: Product,
    slugs: list[str],
    stored: dict | None,
    valg: dict[str, str],
    stemmer: bool = False,
):
    """
    Domslogikken, som både scan-skærmen og gennemse-listen bruger — én
    kilde, så listen aldrig kan sige noget andet end scanningen ville.
    Gemte manuelle domme gælder, medmindre de er modsagt (_foraeldet); alt
    andet beregnes af motoren — på familiens egen tekst OG på OFF's liste,
    hvis den er en anden, og det værste vinder. Ellers ville et allergen,
    der slås til i dag, ikke få at vide, at OFF's liste nævner det.
    Returnerer også den tekst, der skal vises: den, fundet står i. Ingen
    sideeffekter:
    kø og scanlog hører til i scan-endpointet.
    """
    from .matcher import AllergenVerdict

    if stored is None:
        stored = {
            v.allergen.slug: v
            for v in db.scalars(
                select(Verdict).where(
                    Verdict.household_id == hh_id, Verdict.product_ean == product.ean
                )
            )
        }
    stale = [
        slug
        for slug, v in stored.items()
        if v.basis == Basis.MANUAL.value and _foraeldet(v, slug, product, valg)
    ]

    def motor(slug: str, tekst: str | None):
        c = _doem(slug, tekst, valg, product.off_allergen_tags, product.off_trace_tags)
        if c.state == State.UNKNOWN and _er_loes(product.ean) and RULES.ligner(slug, tekst):
            # »Snacktomater«, »Bannan«: navnet er alt, appen ved, så det skal ses efter.
            c.state, c.basis = State.TRACE_RISK, Basis.OCR_FUZZY
        return c

    def alvor(c) -> int:
        return _ALVOR.get(c.state.value, 0)

    paa_billedet = {s: c for s in slugs if s in stored and s not in stale
                    and not _spor_vejer(stored[s], s, product, valg) and (c := _nyt_paa_billedet(db, product, s, stored[s], valg))}
    aabne = [
        s for s in slugs
        if s in stale or s not in stored or stored[s].basis != Basis.MANUAL.value
        or _spor_vejer(stored[s], s, product, valg)
    ]
    beregnet = {s: motor(s, product.ingredients_text) for s in aabne}
    vist = product.ingredients_text
    if (aabne and (product.off_liste or "").strip()
            and ingredients_hash(product.off_liste) != product.ingredients_hash):
        fra_off = {s: motor(s, product.off_liste) for s in aabne}
        if any(alvor(fra_off[s]) > alvor(beregnet[s]) for s in aabne):
            vist = product.off_liste
            for s in aabne:
                if alvor(fra_off[s]) >= alvor(beregnet[s]):
                    beregnet[s] = fra_off[s]
                else:
                    # Fundet i familiens tekst, som ikke er den viste: ordet
                    # skal stå der, men en position ville pege forkert.
                    for h in beregnet[s].hits:
                        h.start = h.end = None

    # Listen har et menneske taget stilling til; det er kun billedet, der er nyt.
    beregnet |= paa_billedet

    # Kun hvor familien ikke selv har svaret. Og kun fra »ved det ikke«: gult og rødt står allerede.
    andres = _andres(db, hh_id, product, slugs, valg) if not stemmer else {}        # dér tælles de i stedet
    for s in list(andres):
        if s in beregnet:
            if andres[s] == "contains" and beregnet[s].state == State.UNKNOWN:
                beregnet[s].state, beregnet[s].basis = State.TRACE_RISK, Basis.ANDEN_FAMILIE
        # Har familien selv svaret, gælder det. Er de to uenige om den samme opskrift, har en af dem
        # overset noget, og så SIGES det på varen. Farven er stadig familiens egen.
        elif andres[s] != "contains" or stored[s].state != State.FREE.value:
            del andres[s]

    rows = []
    verdicts = []
    for slug in slugs:
        computed = beregnet.get(slug)
        if computed is None:
            v = stored[slug]
            state, basis, evidence = v.state, v.basis, v.evidence
        else:
            state, basis = computed.state.value, computed.basis.value
            evidence = [asdict(h) for h in computed.hits]

        meta = RULES.allergens[slug]["meta"]
        rows.append(
            {
                "slug": slug,
                "name": meta["name_da"],
                "eu14": bool(meta.get("eu14")),
                "state": state,
                "basis": basis,
                "evidence": evidence,
                "stale": slug in stale,
                "anden": andres.get(slug),
                # OFF har et spormærke, men ingen liste. Motoren ser kun på mærker, når
                # der er en tekst, så det skal siges for sig.
                "maerket": state == State.UNKNOWN.value and _maerket(
                    slug, product.off_allergen_tags, product.off_trace_tags,
                    valg.get(slug) != "spor_ok") > 0,
                # Pakken nævner spor, og familien har sagt, at det er i orden. Det skal
                # stadig STÅ der: den, der har barnet i dag, skal kunne se det.
                "spor_ok": valg.get(slug) == "spor_ok" and _naevner_spor(slug, product),
            }
        )
        if computed is not None:
            verdicts.append(computed)
        else:
            verdicts.append(AllergenVerdict(slug, State(state), Basis(basis)))

    return rows, verdicts, stale, vist


_net_laas, _net_loekke = threading.Lock(), None


def _net() -> asyncio.AbstractEventLoop:
    """
    Én løkke, der bliver ved, KUN til opslag på nettet: den rører aldrig databasen.
    asyncio.run() lukker sin egen og venter først på et navneopslag (DNS), der hænger,
    også længe efter at opslaget selv har givet op. Så var pladsen ledig, men tråden ikke.
    """
    global _net_loekke
    with _net_laas:
        if _net_loekke is None:
            _net_loekke = asyncio.new_event_loop()
            threading.Thread(target=_net_loekke.run_forever, daemon=True, name="net").start()
        return _net_loekke


# Et opslag holder en af de fyrre tråde, alle ruter deler, i op til otte sekunder. Uden
# et loft kunne en fremmed med mange langsomme opslag få hele appen til at vente.
# Familien har sine egne pladser, så de stadig kan slå nye varer op imens.
_OPSLAG = {False: threading.BoundedSemaphore(10), True: threading.BoundedSemaphore(10)}


async def _ensure_product(db: Session, ean: str, refresh: bool = False) -> tuple[Product | None, str]:
    """Returnerer (produkt, kilde). Henter fra OFF hvis ukendt eller forældet. Uden login er en ukendt vare kun til at vise."""
    gem = bool(db.info.get("familie"))
    p = db.get(Product, ean)
    fresh_enough = (
        p is not None
        and p.fetched_at is not None
        and (now().replace(tzinfo=None) - p.fetched_at) < dt.timedelta(days=14)
    )
    if _er_loes(ean):
        return p, "cache" if p is not None else "off_miss"      # ingen andre kender den
    if p is not None and fresh_enough and not refresh:
        return p, "cache"
    # OFF kendte den ikke for lidt siden: spørg ikke igen, hver gang familien scanner sin
    # egen vare. Kun ét døgn: får OFF den, kan listen dér nævne noget, ingen har set.
    if (p is not None and p.off_ukendt_at is not None and not refresh
            and dt.timedelta(0) <= now().replace(tzinfo=None) - p.off_ukendt_at < dt.timedelta(days=1)):
        return p, "off_miss"

    # Fuld ventetid også på en vare, vi kender: et langsomt svar kan være det,
    # der nævner mælk. Giver vi op før tid, bliver varen stående som grøn.
    # Slip databasen, FØR der ventes på nettet. Ellers holdt hvert opslag en
    # af de ti forbindelser i op til otte sekunder, og nummer elleve stoppede
    # hele appen — også for dem, der stod i butikken.
    db.commit()
    plads = _OPSLAG[bool(db.info.get("familie"))]
    if not plads.acquire(blocking=False):
        return p, "off_error"       # »prøv igen«, ikke »findes ikke«
    try:
        res = await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(off.fetch_product(ean), _net()))
    finally:
        plads.release()
    if not res.get("found"):
        # Skeln mellem "OFF kender den ikke" og "OFF kunne ikke nås".
        # Fejlen må ikke ligne et ærligt ikke-fundet — så tror brugeren,
        # at varen er tjekket, når intet opslag overhovedet er sket.
        if res.get("error"):
            return p, "off_error"               # en fejl huskes aldrig
        if p is not None:
            # Uden om objektet: updated_at skal ikke flytte sig af, at nogen scanner.
            db.execute(update(Product).where(Product.ean == ean)
                       .values(off_ukendt_at=now().replace(tzinfo=None), updated_at=Product.updated_at))
            db.commit()
            p = db.get(Product, ean, populate_existing=True)      # kan være slettet imens
        return p, "off_miss"

    # Nogen kan have bekræftet eller slettet varen, mens der blev ventet.
    # Låst: gemte nogen en tekst lige her, blev den ellers overskrevet af OFF's.
    p = db.get(Product, ean, with_for_update=True, populate_existing=True)
    if p is None:
        p = Product(ean=ean)
        # Uden login ser man svaret, men varen gemmes ikke (0.74.0). Ellers kunne en fremmed fylde »Find vare«.
        if gem:
            db.add(p)

    domme = db.execute(
        select(Verdict, Allergen.slug)
        .join(Allergen, Allergen.id == Verdict.allergen_id)
        .where(Verdict.product_ean == ean, Verdict.basis == Basis.MANUAL.value)
    ).all()
    # Varen er fælles, men hver familie har sit eget valg om spor.
    for hh_id in {v.household_id for v, _ in domme}:
        _hold_op_mod_off([(v, s) for v, s in domme if v.household_id == hh_id], p, res["ingredients_text"],
                         res["off_allergen_tags"], res["off_trace_tags"], _husets_spor_valg(db, hh_id))

    # En TOM værdi fra OFF må aldrig overskrive noget, vi allerede har.
    # OFF kender kun ~10 % af familiens varer med ingrediensliste, så
    # "fundet, men uden tekst" er normaltilfældet — og den tekst, et
    # menneske har tastet af den fysiske pakke, er det dyreste arbejde i
    # appen. Har et menneske bekræftet varen, bliver teksten også stående,
    # når OFF har sin egen: den ligger i `off_liste`, og _verdict_rows()
    # læser begge. Før 0.27.1 erstattede OFF's den læste tekst.
    p.name = res["name"] or p.name
    p.brand = res["brand"] or p.brand
    p.quantity = res["quantity"] or p.quantity
    p.image_url = res["image_url"] or p.image_url
    behold = bool(domme) and bool((p.ingredients_text or "").strip())
    if res["ingredients_text"]:
        if not behold:
            p.ingredients_text = res["ingredients_text"]
            p.ingredients_lang = res["ingredients_lang"]
            p.ingredients_hash = ingredients_hash(res["ingredients_text"])
        p.off_liste = res["ingredients_text"]
    # source hører til HELE rækken, ikke kun teksten: navn, mærke, mængde
    # og billede kom fra OFF uanset. attribution() tæller på det felt for
    # at opfylde ODbL — se NOTICE.md.
    p.source = "off"
    p.off_allergen_tags = res["off_allergen_tags"]
    p.off_trace_tags = res["off_trace_tags"]
    p.fetched_at, p.off_ukendt_at = now().replace(tzinfo=None), None
    if p not in db:
        return p, "off"
    db.flush()

    # Fuldt ingrediensindeks — til filtrering, ikke til domme. Se ingredients.py.
    ix.index_product(db, ean, None if behold else res.get("ingredients"),
                     res["off_allergen_tags"],
                     p.soegetekst)
    db.flush()
    return p, "off"


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------


@app.get("/api/profiles")
def list_profiles(
    # require_user, ikke require_curator: allergensættet er familiens
    # DELTE indstilling, og en inviteret bidragyder skal hente det samme
    # sæt som familien selv — ellers kunne hun ende med at tjekke for de
    # forkerte allergener. Der er ikke noget navn at skjule for hende
    # længere (se Profile.name), kun allergenerne, og dem må hun kende
    # for at kunne hjælpe med rigtige billeder.
    user: User = Depends(require_user),
    db: Session = Depends(get_session, scope="function"),
):
    hh = _hus(db, user)
    out, orden = [], {s: n for n, s in enumerate(RULES.allergens)}
    for prof in db.scalars(select(Profile).where(Profile.household_id == hh.id)):
        out.append(
            {
                "id": prof.id,
                "allergens": [
                    {
                        "slug": pa.allergen.slug,
                        "name": pa.allergen.name_da,
                        "severity": pa.severity,
                        "active": pa.active,
                        "eu14": pa.allergen.eu14,
                    }
                    for pa in sorted(prof.allergens, key=lambda pa: orden.get(pa.allergen.slug, len(orden)))
                ],
            }
        )
    if out:
        out[0]["tjekker"] = personer(user, db)      # hvem der tjekkes for, i samme svar som barnets liste
    return out


@app.get("/api/personer")
def personer(user: User = Depends(require_user), db: Session = Depends(get_session, scope="function")):
    """Dem, der kan tjekkes for, og hvad det giver tilsammen: det sæt og de valg om spor, alt regnes ud fra."""
    valgte = {p["id"] for p in _valgte(db, user)}
    slugs, spor = _brugers_slugs(db, user), _spor_valg(db, user)
    return {"personer": [{"id": p["id"], "navn": p["navn"], "familie": p["familie"], "delt": p["delt"], "valgt": p["id"] in valgte,
                          "allergener": {s: p["spor"].get(s, "strict") for s in p["slugs"]}} for p in _personer(db, user)],
            # Familier, der ikke har sagt ja til hendes nye login endnu. Deres barn er IKKE med, og det skal siges. Kun
            # antallet: den, der nulstillede, kan være logget ind, og hvem hun ellers hjælper, er ikke deres sag.
            "afventer": (n := db.scalar(select(func.count()).select_from(Medlem).where(Medlem.user_id == user.id, Medlem.afventer.is_(True))) or 0
                         if user.role == "contributor" else 0),
            "hos": [db.get(Household, h).name for h in _familier(db, user)] if n else [],
            "slugs": slugs, "spor": {s: spor.get(s, "strict") for s in slugs}}


class PersonIn(BaseModel):
    navn: str = Field(min_length=1, max_length=40)
    allergener: dict[str, str]
    delt: bool = False


def _person_ind(body: PersonIn) -> dict:
    navn = " ".join("".join(c if c.isprintable() else " " for c in body.navn).split())
    if not navn:
        raise HTTPException(400, "Skriv et navn eller et forbogstav.")
    if any(s not in RULES.allergens or v not in SPOR_VALG for s, v in body.allergener.items()):
        raise HTTPException(400, "ukendt allergen eller valg om spor")
    if not body.allergener:
        raise HTTPException(400, "Vælg mindst én allergi.")
    return {"navn": navn, "allergener": {s: body.allergener[s] for s in _i_orden(body.allergener)}, "delt": body.delt}


@app.post("/api/personer")
def ny_person(body: PersonIn, user: User = Depends(require_curator), db: Session = Depends(get_session, scope="function")):
    hh = _hus(db, user)
    if (db.scalar(select(func.count()).select_from(Person).where(Person.household_id == hh.id)) or 0) >= 10:
        raise HTTPException(400, "Der er ikke plads til flere.")
    ind = _person_ind(body)
    p = Person(household_id=hh.id, **ind, til=dict.fromkeys(ind["allergener"], now().replace(tzinfo=None).isoformat()))
    db.add(p)
    db.commit()
    return {"ok": True, "id": p.id}


def _find_person(db: Session, id_: int, user: User) -> Person:
    p = db.get(Person, id_) if 0 < id_ < 2**31 else None
    if p is None or p.barnet or p.household_id != _hus(db, user).id:
        raise HTTPException(404, "personen findes ikke")
    return p


class BarnetIn(BaseModel):
    navn: str = Field(max_length=40)


@app.put("/api/personer/0")
def kald_barnet(body: BarnetIn, user: User = Depends(require_curator), db: Session = Depends(get_session, scope="function")):
    """Hvad barnet hedder i appen, så en hjælper kan se forskel på to. Tomt sletter det igen."""
    hh, navn = _hus(db, user), " ".join("".join(c if c.isprintable() else " " for c in body.navn).split())
    p = db.scalar(select(Person).where(Person.household_id == hh.id, Person.barnet.is_(True)))
    if p is None and navn:
        db.add(Person(household_id=hh.id, navn=navn, allergener={}, delt=True, barnet=True))
    elif p is not None and navn:
        p.navn = navn
    elif p is not None:
        db.delete(p)
    db.commit()
    return {"ok": True}


@app.put("/api/personer/{id_}")
def ret_person(id_: int, body: PersonIn, user: User = Depends(require_curator), db: Session = Depends(get_session, scope="function")):
    p, ind = _find_person(db, id_, user), _person_ind(body)
    nu, gamle, til = now().replace(tzinfo=None).isoformat(), p.allergener or {}, p.til or {}
    # Det første tidspunkt bliver stående, også når et allergen tages af og sættes på igen.
    p.til = {**dict.fromkeys(gamle, LAENGE_SIDEN.isoformat()), **dict.fromkeys((s for s in ind["allergener"] if s not in gamle), nu), **til}
    for n, v in ind.items():
        setattr(p, n, v)
    db.commit()
    return {"ok": True}


@app.delete("/api/personer/{id_}")
def slet_person(id_: int, user: User = Depends(require_curator), db: Session = Depends(get_session, scope="function")):
    """Listen slettes. Svarene på varerne er fælles og bliver."""
    db.delete(_find_person(db, id_, user))
    db.execute(delete(MappeArk).where(MappeArk.household_id == user.household_id, MappeArk.person_id == id_))
    db.commit()
    return {"ok": True}


class ValgIn(BaseModel):
    valgte: list[int]


@app.post("/api/personer/valg")
def vaelg_personer(body: ValgIn, user: User = Depends(require_user), db: Session = Depends(get_session, scope="function")):
    """Alle, brugeren kan se nu, skrives ned som til eller fra. En, der kommer til siden, følger rollen."""
    alle = [p["id"] for p in _personer(db, user) if p["slugs"]]
    if not set(body.valgte) & set(alle):
        raise HTTPException(400, "Vælg mindst én.")
    r = db.get(PersonValg, user.id)
    if r is None:
        r = PersonValg(user_id=user.id)
        db.add(r)
    r.valg = {str(i): i in body.valgte for i in alle}
    db.commit()
    return personer(user, db)


class ToggleIn(BaseModel):
    slug: str
    active: bool
    severity: str | None = None     # valget om spor, se SPOR_VALG. None: rør det ikke


@app.post("/api/profiles/{profile_id}/allergens")
def toggle_allergen(
    profile_id: int,
    body: ToggleIn,
    user: User = Depends(require_curator),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Slå et allergen til/fra for HELE familien — uden at røre produktdata
    eller domme.

    Siden 0.20.0 er dette PWA'ens egen skrivevej for curator/admin:
    chipsene under Indstillinger kalder ruten direkte, og ændringen
    gælder med det samme på alle telefoner, der er logget ind (se
    `effektivAllergener()` i app/static/index.html). Den anonyme vej er
    stadig `allergens=` på `/api/scan` — men den vælger kun, hvad ÉN
    scanning skal vurderes imod, den skriver ingenting.
    """
    if body.severity is not None and body.severity not in SPOR_VALG:
        raise HTTPException(400, "ukendt valg om spor")
    hh = _hus(db, user)
    prof = db.get(Profile, profile_id)
    if prof is None or prof.household_id != hh.id:
        raise HTTPException(404, "ukendt profil")
    a = db.scalar(select(Allergen).where(Allergen.slug == body.slug))
    if a is None:
        raise HTTPException(404, "ukendt allergen")
    pa = db.scalar(
        select(ProfileAllergen).where(
            ProfileAllergen.profile_id == profile_id,
            ProfileAllergen.allergen_id == a.id,
        )
    )
    if pa is None:
        pa = ProfileAllergen(profile_id=profile_id, allergen_id=a.id)
        db.add(pa)
    # Kun FØRSTE gang. Slås den fra og til igen, er det det samme spørgsmål, ikke et nyt.
    if pa.til_at is None and body.active != bool(pa.active):
        pa.til_at = now().replace(tzinfo=None) if body.active else LAENGE_SIDEN
    pa.active = body.active
    if body.severity is not None:
        pa.severity = body.severity
    db.commit()
    return {"ok": True}


@app.get("/api/scan/{ean}")
def scan(
    ean: str,
    allergens: str | None = None,
    refresh: bool = False,
    spor: str | None = Query(None, max_length=2000),
    hvem: str | None = Query(None, max_length=200),
    bruger: User | None = Depends(current_user),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Åbent endpoint — ingen login.

    `allergens` er en kommasepareret liste af slugs. Frontend sender den
    fra localStorage, så man kan scanne og filtrere uden konto overhovedet.
    Er den ikke sat, falder vi tilbage til den gemte profil.
    """
    db.info["familie"] = bruger is not None
    for sidste in (False, True):
        try:
            # I sin egen tråd, ikke på den fælles løkke (derfor `def`, ikke `async def`):
            # ventede en scanning dér på en vare, et svar havde låst, kunne svaret
            # aldrig slippe låsen igen, og hele appen stod stille, til den blev
            # genstartet. En rute, der rører databasen, må aldrig være `async`.
            return asyncio.run(_slaa_op(ean, allergens, refresh, bruger, db, spor, _hvem(hvem)))
        except IntegrityError:
            # To scannede den samme nye vare på én gang, og den anden nåede at
            # oprette den (eller dens plads i køen). Nu findes den, så prøv om.
            db.rollback()
            if sidste:
                raise


async def _slaa_op(ean: str, allergens: str | None, refresh: bool,
                   bruger: User | None, db: Session, spor: str | None = None, hvem: frozenset[int] = frozenset()) -> dict:
    ean = "".join(ch for ch in ean if ch.isdigit())
    if not 8 <= len(ean) <= 14:
        raise HTTPException(400, "stregkoden ser ikke rigtig ud")

    hh = _hus(db, bruger)
    # Profilen vælges IKKE af kalderen længere. Før kom `profile_id` fra
    # query-strengen og blev slået op uden at tjekke husstanden, så en
    # fremmed kunne vælge et andet barns profil og få DENS allergensæt
    # personaliseret ud. Appen sendte den aldrig selv — frontend bruger
    # `allergens=`.
    prof = db.scalar(select(Profile).where(Profile.household_id == hh.id))
    # ?refresh=true springer 14-dages-cachen over. Den må en ulogindet
    # kalder ikke styre.
    #
    # BEMÆRK at hegnet kun dækker den TVUNGNE genhentning. En ukendt
    # stregkode giver stadig ét udgående Open Food Facts-kald, uanset hvem
    # der spørger — det er prisen for, at opslaget er åbent. Varen gemmes
    # kun, når nogen er logget ind (0.74.0), så uden login koster samme
    # ukendte stregkode et friskt kald hver gang; _OPSLAG er loftet.
    if refresh and bruger is None:
        refresh = False
    if allergens is not None:
        slugs = _i_orden(s for s in (t.strip() for t in allergens.split(",")) if s in RULES.allergens)
        if not slugs:
            raise HTTPException(400, "ingen gyldige allergener angivet")
    elif bruger is not None:
        slugs = _brugers_slugs(db, bruger)
    else:
        # En anonym kalder uden `allergens=` får ALLE 17 vurderet — ikke
        # barnets sæt. Faldt vi tilbage på profilen, ville selve svarets
        # LÆNGDE røbe, hvilke fire allergener barnet reagerer på, uden at
        # nogen havde spurgt om det. Appen selv sender altid parameteren
        # (frontend læser den af localStorage).
        slugs = list(RULES.allergens)

    product, source = await _ensure_product(db, ean, refresh=refresh)

    if product is None and source == "off_error":
        # Ingen kø og ingen "findes ikke" — opslaget er ikke sket.
        return {
            "ean": ean,
            "found": False,
            "result": "error",
            "message": "Open Food Facts kunne ikke nås fra serveren. Varen er "
                       "IKKE slået op. Prøv igen om lidt, eller læs pakken.",
            "allergens": [],
        }

    if product is None:
        # Køen er familiens egen: den føres kun, når nogen er logget ind.
        # Ellers kunne enhver på internettet fylde arbejdsbunken — og
        # genåbne poster, familien havde lukket.
        if bruger is not None:
            for h in dict.fromkeys(v["hh"] for v in _valgte(db, bruger)):
                _queue(db, h, ean, "not_found")
        db.commit()
        return {
            "ean": ean,
            "found": False,
            "result": "unknown",
            # Køen føres kun for familien, så beskeden må ikke love en
            # fremmed, at varen er lagt i den — eller bede dem om at gøre
            # noget, de ikke har adgang til.
            "message": (
                "Ikke i Open Food Facts. Appen ved ingenting om den her vare — "
                "læs etiketten."
                if bruger is None else
                "Ikke i Open Food Facts. Tag et billede af ingredienserne, så læser "
                "appen dem. Varen står også under »Mangler svar«."
                if bruger.role in ("curator", "admin") else
                # En bidragyder kan ikke se »Mangler svar« — peg hende ikke
                # hen på en fane, der ikke findes på hendes telefon.
                "Ikke i Open Food Facts. Tag et billede af ingredienserne, så kan "
                "familien bekræfte varen."
            ),
            "allergens": [],
            # Samme betydning som i svaret nederst. Uden den vidste
            # frontend ikke, at køen var vokset, og tallet på »Mangler
            # svar« stod stille netop for de ukendte varer.
            "gemt": bruger is not None,
        }

    familier = _pr_familie(db, bruger, slugs, EGET if allergens is None else spor, hvem)
    if bruger is None and familier[0][0] != FLERTAL:
        db.info["andres"] = {}      # en fremmed skal ikke kunne læse ud af svarene, hvad et andet barn ikke tåler
    domme = {h: d.get(ean, {}) for h, d in _domme(db, [h for h, _, _ in familier], [ean]).items()}
    # Ét opslag, ikke ét pr. allergen pr. person. Intet herunder gemmer et billede.
    db.info["deklarationer"] = {ean: db.execute(select(ProductPhoto.fil, ProductPhoto.taget_at).where(
        ProductPhoto.product_ean == ean, ProductPhoto.slags == "deklaration")).all()}
    rows, verdicts, _, vist = _samlet_dom(db, product, familier, domme)
    fotos = _foto_svar(db, ean, bruger)
    result = aggregate(verdicts)
    personer = _farve_pr_person(db, product, domme, bruger, hvem)

    # Hver families egen bunke. En fremmeds opslag må hverken lægge noget i den eller genåbne en
    # lukket post. »Mangler svar« er barnets liste: det, kun en anden mangler svar på, hører ikke til dér.
    for h, fam_slugs, valg in familier if bruger is not None else ():
        if _verdict_rows(db, h, product, fam_slugs, domme[h], valg)[2]:
            venter_i_forvejen = db.scalar(select(ReviewItem.id).where(
                ReviewItem.household_id == h, ReviewItem.product_ean == ean,
                # Uanset grund: venter den i forvejen, beholder posten sin gamle grund, og
                # så kom der en besked ved hver eneste scanning.
                ReviewItem.status == "pending"))
            _queue(db, h, ean, "recipe_changed")
            if venter_i_forvejen is None:       # kun første gang, ikke ved hver scanning
                besked.varsl(db, h, ean, bruger)
        koe_result = result if not personer else aggregate(_verdict_rows(
            db, h, product, _husets_slugs(db, h), domme[h], _husets_spor_valg(db, h))[1])
        # Frugt og grønt kommer kun på listen, når nogen SPØRGER (opret_loes). At åbne en for at
        # se på den er ikke et spørgsmål.
        if not _er_loes(ean) and (koe_result in ("unverified", "caution") or not product.ingredients_text):
            _queue(db, h, ean, "no_ingredients" if not product.ingredients_text else "maybe_hit")

    db.commit()

    return {
        "ean": ean,
        "found": True,
        "source": source,
        "result": result,
        "nyt_saet": _nyt_saet(db, bruger, slugs),
        "fotos": fotos,
        "billedet_naevner": _billedet_naevner(db, ean, [(sl, domme.get(h, {})) for h, sl, _ in familier]) if "deklaration" in fotos and familier[0][0] != FLERTAL else [],
        "hos_jer": _hos_jer({(h, s): v for h, d in domme.items() for s, v in d.items()}, fotos, bruger),
        "gentjek": _gentjek_i(db, list(domme), bruger, ean).get(ean, []),
        "loes": _er_loes(ean),
        # Kun til familien: en fremmed skal ikke kunne se, hvad der er på jeres liste.
        "foelges": [RULES.allergens[s]["meta"]["name_da"] for s in foelges_med(product.navn_manuelt or "", slugs)]
        if _er_loes(ean) and bruger is not None else [],
        "product": {
            "name": _visningsnavn(product),
            # Er det viste navn familiens eget? Siden 0.26.0 afgør flaget
            # ikke længere OM feltet vises (det gør det altid), men om
            # feltet er FORUDFYLDT eller står tomt med OFF's navn som
            # pladsholder. Se openConfirm() i static/index.html.
            "navn_er_vores": product.navn_manuelt is not None,
            # Open Food Facts' eget navn, råt. Uden det var overskrivningen
            # en envejsdør: skrev familien først et navn, vandt det for
            # evigt i visningen (_visningsnavn()), OFF's blev usynligt
            # overalt, og NavnIn kræver mindst ét tegn — så det kunne ikke
            # ryddes igen uden adgang til databasen. Nu kan de altid se,
            # hvad de overskriver, og skrive det tilbage. Feltet er OFF's
            # egne, offentlige data og udstiller intet om familien.
            "navn_off": product.name,
            "brand": product.brand,
            "quantity": product.quantity,
            "image_url": product.image_url,
            "ingredients_text": vist,
            "ingredients_parsed": normalize(vist),
            "ingredients_lang": product.ingredients_lang,
            "aftryk": _aftryk(product),
            # Hvor I handler, er ikke for alle, selv om varen er det.
            "butikker": _butikker(db, [ean])[ean] if bruger is not None and not _er_loes(ean) else None,
        },
        "allergens": rows,
        "personer": personer,
        # Betyder KUN "lagt i bekræftelseskøen, hvis der var grund til
        # det" — der er ingen dagbog mere (se Scan i app/models.py). Er
        # sessionen løbet ud (30 dage), får man en helt normal dom — men
        # varen lander ikke i køen. Det skal kunne SES på skærmen, ikke
        # kun udledes af at knappen i headeren har skiftet tekst.
        "gemt": bruger is not None,
        # `Profile.name` findes ikke mere (se app/db.py) — der er intet
        # navn tilbage at holde ude af det offentlige opslagsværk. `id`
        # står, hvis noget en dag skal slå profilen op.
        "profile": {"id": prof.id} if (prof and bruger) else None,
    }


def _har_forside(db: Session, ean: str) -> bool:
    return db.scalar(select(ProductPhoto.id).where(
        ProductPhoto.product_ean == ean,
        ProductPhoto.slags == "front").limit(1)) is not None


def _skal_blive(db: Session, f: ProductPhoto) -> bool:
    """Det sidste billede af forsiden på en vare, der er svaret fri. Uden det
    ville varen stå som sikker uden noget at holde den op imod."""
    if not KRAEV_FORSIDE or f.slags != "front" or _er_loes(f.product_ean):
        return False
    andre = db.scalar(select(func.count()).select_from(ProductPhoto).where(
        ProductPhoto.product_ean == f.product_ean,
        ProductPhoto.slags == "front", ProductPhoto.id != f.id))
    return not andre and db.scalar(select(Verdict.id).where(
        Verdict.product_ean == f.product_ean,       # i en hvilken som helst familie
        Verdict.state == State.FREE.value, Verdict.basis == Basis.MANUAL.value).limit(1)) is not None


class ConfirmIn(BaseModel):
    verdicts: dict[str, str]   # {"maelkeprotein": "free", "aeg": "contains"}
    note: str | None = None
    # Den længste rigtige etiket er 3.899 tegn (se TjekIn), og motoren koster kvadratisk på en lang tekst.
    ingredients_text: str | None = Field(default=None, max_length=10_000)   # hvis I taster deklarationen ind selv
    aftryk: str | None = None             # fra scan-svaret; se _aftryk()
    # Valget om spor, som skærmen viste. Den anden forælder kan have ændret det imens.
    spor: dict[str, str] = Field(default_factory=dict)
    navn: str | None = None     # frugt og grønt: navnet, skærmen viste
    # Svar, der er taget tilbage: »jeg er i tvivl«. Uden dem blev et grønt svar stående,
    # selv om det var trykket væk og gemt (0.45.0).
    fortryd: list[str] = Field(default_factory=list, max_length=100)
    # De svar, der stod på skærmen, da panelet blev åbnet. Kommer et af dem uændret med
    # tilbage, er det ikke et nyt svar.
    stod: dict[str, str] = Field(default_factory=dict, max_length=100)
    # Det nyeste gentjek, der stod på skærmen. Et, der kom imens, er ikke set efter.
    gentjek: int = Field(default=0, ge=0, le=2**31 - 1)
    # Det højeste nummer på et billede af ingredienserne, da skærmen blev hentet, se `nr` i _foto_svar() (0: intet). Et, der kom, mens hun svarede, har hun ikke set.
    foto: int | None = Field(default=None, ge=0, le=2**31 - 1)
    # Ét ja til flere varer, se svar_samlet(). Kun til historikken.
    samlet: bool = False


@app.post("/api/products/{ean}/confirm")
def confirm(
    ean: str,
    body: ConfirmIn,
    user: User = Depends(require_curator),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Manuel bekræftelse. Det ENESTE sted en vare kan blive grøn — og derfor
    det eneste sted, der kræver login. Navnet i decided_by kommer fra
    sessionen, ikke fra klienten.
    """
    ean = "".join(ch for ch in ean if ch.isdigit())
    if not 8 <= len(ean) <= 14:
        raise HTTPException(400, "stregkoden ser ikke rigtig ud")
    hh = _hus(db, user)
    # Låst, så forsiden ikke kan slettes mellem prøven herunder og det, der gemmes.
    # (Postgres; SQLite har kun én, der skriver, ad gangen.)
    # populate_existing: svar_loese() har hentet den før låsen, og navnet kan være skiftet.
    product = db.get(Product, ean, with_for_update=True, populate_existing=True)
    valg = _spor_valg(db, user)

    if _er_loes(ean):
        # Teksten ER navnet. Kunne den være en anden, kunne en »Banan« svares fri ud fra
        # en tekst, der ikke nævner banan.
        if product is None or not product.navn_manuelt:
            raise HTTPException(404, "varen findes ikke")
        if body.navn is not None and _loest_navn(body.navn) != _loest_navn(product.navn_manuelt):
            raise HTTPException(409, "Den hedder noget andet nu. Se listen igen.")
        body.ingredients_text = None
    elif KRAEV_FORSIDE and not _har_forside(db, ean):
        # Et »fri«, der allerede står, er ikke nyt. Panelet sender dem alle med
        # tilbage, og ellers kunne en grøn vare fra før ikke rettes til rød: den
        # ville blive stående som grøn. Et nyt »fri« kræver billedet, også når noget
        # andet er rødt: slås det allergen fra i morgen, var varen ellers sikker.
        staar = {slug for v, slug in db.execute(
            select(Verdict, Allergen.slug).join(Allergen, Allergen.id == Verdict.allergen_id)
            .where(Verdict.household_id == hh.id, Verdict.product_ean == ean,
                   Verdict.basis == Basis.MANUAL.value, Verdict.state == State.FREE.value))
            if product is not None and not _foraeldet(v, slug, product, valg)
            and not _spor_vejer(v, slug, product, valg) and _nyt_paa_billedet(db, product, slug, v, valg) is None}
        if any(d == State.FREE.value and s not in staar for s, d in body.verdicts.items()):
            raise HTTPException(409, "Tag et billede af forsiden, før varen kan svares fri. Svarene er ikke gemt.")
    if product is None:
        product = Product(ean=ean, source="manual")
        db.add(product)

    # Sættes en modsigelse på plads, står OFF's liste på skærmen og kommer
    # med retur. Den har vi i forvejen — familiens egen må ikke gå tabt på det.
    er_offs = (
        bool((product.ingredients_text or "").strip()) and bool(product.off_liste)
        and ingredients_hash(body.ingredients_text) == ingredients_hash(product.off_liste)
    )
    uset = body.aftryk is not None and body.aftryk != _aftryk(product)
    if (body.ingredients_text or "").strip() and not er_offs:
        product.ingredients_text = body.ingredients_text
        product.ingredients_lang = "da"
        product.source = "manual"
    product.ingredients_hash = ingredients_hash(product.ingredients_text)

    # Verdict overskrives herunder, så det gamle svar og hvem, der gav det, skrives ned først.
    for at, af, a in _svar_fra_foer(db, hh.id, ean):
        db.add(Svarlog(household_id=hh.id, product_ean=ean, af=af[:120], at=at, art="svar", aendringer=a))
    foer = _manuelle(db, hh.id, ean)
    # Svarede den anden forælder »indeholder«, mens panelet stod åbent, har hun ikke set det, og så må hendes »fri« ikke gøre varen grøn.
    if "stod" in body.model_fields_set and (imens := [(slug, v.decided_by) for v, slug in db.execute(
            select(Verdict, Allergen.slug).join(Allergen, Allergen.id == Verdict.allergen_id).where(
                Verdict.household_id == hh.id, Verdict.product_ean == ean, Verdict.basis == Basis.MANUAL.value,
                # `modsagt`: frugten hedder noget andet nu. Det svar står ikke på skærmen, og så kunne ingen nogensinde rette det.
                Verdict.state == State.CONTAINS.value, Verdict.modsagt.is_not(True), Verdict.decided_by != user.name))
            if body.verdicts.get(slug) == State.FREE.value and slug not in body.stod]):
        raise HTTPException(409, f"{imens[0][1]} har svaret, mens du havde varen åben, at den indeholder "
                                 f"{', '.join(RULES.allergens[s]['meta']['name_da'] for s, _ in imens)}. Dit svar er ikke gemt. Slå varen op igen, og se efter.")
    for_andre = 0 not in {p["id"] for p in _valgte(db, user)}
    svaret = False
    for slug, state in body.verdicts.items():
        if slug not in RULES.allergens:
            raise HTTPException(400, f"ukendt allergen: {slug}")
        if state not in {s.value for s in State}:
            raise HTTPException(400, f"ugyldig tilstand: {state}")
        a = db.scalar(select(Allergen).where(Allergen.slug == slug))
        v = db.scalar(
            select(Verdict).where(
                Verdict.household_id == hh.id,
                Verdict.product_ean == ean,
                Verdict.allergen_id == a.id,
            )
        )
        if body.stod.get(slug) == state and (v is None or v.state != state or v.basis != Basis.MANUAL.value):
            continue        # en anden har taget det tilbage eller rettet det imens
        svaret = True
        staar_ved_magt = (v is not None and v.basis == Basis.MANUAL.value and v.state == state and not v.modsagt
                          and v.ingredients_hash == product.ingredients_hash)
        if v is None:
            v = Verdict(household_id=hh.id, product_ean=ean, allergen_id=a.id)
            db.add(v)
        v.state = state
        v.basis = Basis.MANUAL.value
        v.evidence = []
        v.note = body.note
        v.ingredients_hash = product.ingredients_hash
        # Det mildeste af det, hun så, og det, der gælder nu: et svar tæller aldrig for
        # et strengere spørgsmål, end der blev stillet.
        spurgt = min((s if s in SPOR_VALG else "strict" for s in (valg.get(slug), body.spor.get(slug))),
                     key=SPOR_VALG.get)
        # Tjekker hun ikke for barnet, og er svaret det samme som før, må det ikke blive svagere:
        # ellers blev barnets grønne vare gul, fordi en, der tåler spor, trykkede »Gem«.
        v.spor_valg = max(spurgt, v.spor_valg, key=lambda x: SPOR_VALG.get(x, 1)) if staar_ved_magt and for_andre else spurgt
        # Det ENESTE sted, en modsigelse kan ryddes — og kun hvis OFF's
        # nuværende oplysninger var dem, mennesket havde foran sig.
        v.modsagt = uset and (bool(v.modsagt) or max(
            _navngivet(slug, product.off_liste, spor=valg.get(slug) != "spor_ok"),
            _maerket(slug, product.off_allergen_tags, product.off_trace_tags, valg.get(slug) != "spor_ok"),
        ) > _ALVOR.get(state, 0))
        v.decided_by = user.name
        v.decided_at = now().replace(tzinfo=None)

    if body.ingredients_text:
        ix.index_product(db, ean, None, [], product.soegetekst)

    # Kun et svar tager varen af listen. En tekst alene er ikke et svar.
    for item in db.scalars(
        select(ReviewItem).where(
            ReviewItem.household_id == hh.id,
            ReviewItem.product_ean == ean,
            # Også en, der var fjernet: nu er den besvaret, og ændres opskriften,
            # skal den på listen igen.
            ReviewItem.status.in_(("pending", "fjernet")),
        )
    ) if svaret else ():
        item.status = "done"
        item.resolved_at = now().replace(tzinfo=None)
    # Også gemt uden ændring: så er der set på det.
    set_efter = bool(svaret or body.verdicts) and _luk_gentjek(db, hh.id, ean, body.gentjek)

    # Dagplejerens nye billede kom, mens panelet stod åbent: det er nyere end svaret, for hun har ikke set det.
    # Også når det er taget før det, hun så: det kan være den anden halvdel af listen, sendt senere fra en telefon uden signal.
    if svaret and body.foto is not None and (usete := db.scalars(select(ProductPhoto).where(
            ProductPhoto.product_ean == ean, ProductPhoto.slags == "deklaration", ProductPhoto.id > body.foto)).all()):
        for f in usete:
            f.taget_at = now().replace(tzinfo=None) + dt.timedelta(seconds=1)
        _queue(db, hh.id, ean, "nyt_foto")

    # Sidst, så varen kommer på listen igen, også når noget andet blev svaret samtidig.
    vaek = [s for s in body.fortryd if s not in body.verdicts]
    if vaek and db.execute(delete(Verdict).where(
            Verdict.household_id == hh.id, Verdict.product_ean == ean, Verdict.basis == Basis.MANUAL.value,
            Verdict.allergen_id.in_(select(Allergen.id).where(Allergen.slug.in_(vaek))))).rowcount:
        _queue(db, hh.id, ean, "fortrudt")
    efter = _manuelle(db, hh.id, ean)
    if aendret := {s: [foer.get(s), efter.get(s)] for s in _i_orden([*foer, *efter]) if foer.get(s) != efter.get(s)}:
        _log(db, hh.id, ean, user, "svar", aendret, "samlet" if body.samlet else None)
    elif svaret or set_efter:           # de samme svar igen: så er der set på den
        _log(db, hh.id, ean, user, "gentjek_ok" if set_efter else "igen")

    db.commit()
    # Farven, som varen HAR nu. Et svar kan være sprunget over, se `stod`.
    slugs = _brugers_slugs(db, user)
    return {"ok": True, "result": aggregate(_verdict_rows(db, hh.id, product, slugs, None, valg)[1]) if slugs else None}


# ---------- en ny allergi, og varerne er de samme (0.64.0) ----------
# Slås kiwi til, mangler HVER vare et svar om kiwi. Appen må ikke selv svare fri, men den kan
# læse alt, den har om varen, og samle dem, hvor der intet er at være i tvivl om. Et menneske
# ser listen og siger ja til dem på én gang. Er der den mindste tvivl, er varen ikke med.

# Var slået til, før det blev skrevet ned hvornår.
LAENGE_SIDEN = dt.datetime(1970, 1, 1)


def _slaaet_til(db: Session, hh_id: int) -> dict[str, dt.datetime]:
    """
    Hvornår blev der FØRSTE gang spurgt til hvert allergen? På alle lister i huset, også dem, der
    ikke er valgt nu, og også det, der er slået fra igen: så har spørgsmålet været der før, og en
    vare uden svar kan være ladt åben med vilje.
    """
    ud: dict[str, dt.datetime] = {}

    def set_(slug: str, at: dt.datetime) -> None:
        ud[slug] = min(ud.get(slug, at), at)
    for slug, at, til in db.execute(select(Allergen.slug, ProfileAllergen.til_at, ProfileAllergen.active).join(
            ProfileAllergen, ProfileAllergen.allergen_id == Allergen.id).join(
            Profile, Profile.id == ProfileAllergen.profile_id).where(Profile.household_id == hh_id)):
        if til or at:
            set_(slug, at or LAENGE_SIDEN)
    for p in db.scalars(select(Person).where(Person.household_id == hh_id, Person.barnet.is_(False))):
        for slug in {*(p.allergener or {}), *(p.til or {})}:
            at = (p.til or {}).get(slug)
            set_(slug, dt.datetime.fromisoformat(at) if at else LAENGE_SIDEN)
    return ud


def _kan_samles(db: Session, hh_id: int, p: Product, domme: dict, slugs: list[str], valg: dict[str, str],
                til: dict[str, dt.datetime], fotos: list[ProductPhoto], uenig: bool, svaret_foer: set[str]) -> dict | None:
    """
    Kan de allergener, der mangler svar på varen, svares fri i ét ja sammen med andre varer?
    Kun når ALT det her holder; ellers None, og så står varen på »Mangler svar« som før:
    - et menneske har svaret på varen, og hverken listen eller billedet er ændret siden
    - det, der mangler, er slået til EFTER det svar. Ellers blev det ladt åbent med vilje
    - intet af det, appen ved, nævner det: listen, OFF's liste og mærker, navnet, forsiden og
      hvert billede af ingredienserne, heller ikke som »måske« eller et fejllæst ord
    """
    from .ocr_klient import SVAERT, er_laest, forsidetekst, gemt_laesning

    manuelle = {s: v for s, v in domme.items() if v.basis == Basis.MANUAL.value}
    mangler = [s for s in slugs if s not in manuelle]
    # Et svar om netop det her, der er taget tilbage, er tvivl.
    if not manuelle or not mangler or uenig or svaret_foer & set(mangler):
        return None
    sidst = max(manuelle.values(), key=lambda v: v.decided_at)
    if any(v.ingredients_hash != p.ingredients_hash for v in [sidst, *(manuelle[s] for s in slugs if s in manuelle)]):
        return None
    if any(_foraeldet(v, s, p, valg) or _spor_vejer(v, s, p, valg) or _nyt_paa_billedet(db, p, s, v, valg) for s, v in manuelle.items() if s in slugs):
        return None
    if any(sidst.decided_at >= til.get(s, dt.datetime.min) for s in mangler):
        return None
    navn, loes = (_visningsnavn(p) or "").strip(), _er_loes(p.ean)
    if not navn:
        return None
    # OFF's egne mærker: kiwi og banan har ikke et, reglerne kender, men det kan stå der.
    maerker = " , ".join(re.sub(r"^\w\w:", "", t).replace("-", " ") for t in [*(p.off_allergen_tags or []), *(p.off_trace_tags or [])])
    tekster = [navn, p.brand or "", maerker]
    if loes:
        if foelges_med(navn, mangler):
            return None
    else:
        tekst = p.ingredients_text or ""
        if HUL in tekst:            # der mangler en linje i listen, se ocr.py
            return None
        if len(re.findall(r"[^\W\d_]{3,}", tekst)) < 2 or (KRAEV_FORSIDE and not any(f.slags == "front" for f in fotos)):
            return None
        tekster += [tekst, p.off_liste or ""]
        mappe = _billedmappe()
        for f in fotos:
            if f.taget_at > sidst.decided_at:
                return None
            if f.slags == "front":
                # Ulæst er ikke »nævner intet«: forsidetekst() siger også "", når læseren svigtede.
                if not er_laest(mappe / f.fil):
                    forsidetekst(mappe / f.fil)      # bestiller den
                    return None
                tekster.append(forsidetekst(mappe / f.fil) or "")
                continue
            hvad, laest = gemt_laesning(mappe / f.fil)
            # Samme krav, som før der foreslås »fri« ved et enkelt billede.
            if hvad != "læst" or laest.get("confidence", 0) < SVAERT or laest.get("found_section") is False or laest.get("huller"):
                return None
            tekster += [laest.get("text") or "", laest.get("mere") or "", laest.get("raw") or ""]
    rows, _, _, _ = _verdict_rows(db, hh_id, p, mangler, domme, valg)
    if any(r["state"] != State.UNKNOWN.value or r["maerket"] or r["basis"] != Basis.NOT_FOUND_IN_TEXT.value for r in rows):
        return None
    # Uden valget om spor: her tæller også det, der er i orden.
    if any(RULES.evaluate(s, t, ocr=ocr).state != State.UNKNOWN or RULES.skal_ses_efter(s, t, ocr=ocr)
           for s in mangler for t in tekster if t.strip() for ocr in (False, True)):
        return None
    if loes and any(RULES.ligner(s, navn) for s in mangler):
        return None
    grundlag = [p.ingredients_hash or "", _aftryk(p), navn, sorted(f.id for f in fotos), sorted(f"{s}:{valg.get(s, 'strict')}" for s in mangler)]
    return {"mangler": mangler, "aftryk": hashlib.sha256(json.dumps(grundlag).encode()).hexdigest()[:24]}


def _samles(db: Session, user: User, eans: list[str] | None = None) -> list[tuple[Product, dict]]:
    hh = _hus(db, user)
    slugs, valg, til = _brugers_slugs(db, user), _spor_valg(db, user), _slaaet_til(db, hh.id)
    kun = (lambda k: k.in_(eans)) if eans is not None else (lambda k: k.is_not(None))
    domme: dict[str, dict] = {}
    for v, slug in db.execute(select(Verdict, Allergen.slug).join(Allergen, Allergen.id == Verdict.allergen_id)
                              .where(Verdict.household_id == hh.id, kun(Verdict.product_ean))):
        domme.setdefault(v.product_ean, {})[slug] = v
    # Er intet slået til siden det ældste svar, er der intet at samle.
    if not domme or not any(t > min(v.decided_at for d in domme.values() for v in d.values() if v.decided_at) for t in til.values()):
        return []
    fotos: dict[str, list[ProductPhoto]] = {}
    for f in db.scalars(select(ProductPhoto).where(kun(ProductPhoto.product_ean))):
        fotos.setdefault(f.product_ean, []).append(f)
    uenige = set(db.scalars(select(Gentjek.product_ean).where(Gentjek.household_id == hh.id)))
    svaret: dict[str, set[str]] = {}
    for e, a in db.execute(select(Svarlog.product_ean, Svarlog.aendringer).where(Svarlog.household_id == hh.id, kun(Svarlog.product_ean))):
        svaret.setdefault(e, set()).update(a or {})
    if eans is None:
        _hent_andres(db)
    ud = []
    for p in db.scalars(select(Product).where(Product.ean.in_(list(domme)))):
        if k := _kan_samles(db, hh.id, p, domme[p.ean], slugs, valg, til, fotos.get(p.ean, []), p.ean in uenige, svaret.get(p.ean, set())):
            ud.append((p, k))
    _slip_listen(db)
    return ud


@app.get("/api/nye-allergier")
def nye_allergier(user: User = Depends(require_curator), db: Session = Depends(get_session, scope="function")):
    """Varerne, hvor en ny allergi kan svares fri i ét ja. Se _kan_samles()."""
    fund = _samles(db, user)
    forsider = dict(db.execute(select(ProductPhoto.product_ean, func.max(ProductPhoto.id)).where(
        ProductPhoto.slags == "front").group_by(ProductPhoto.product_ean)).all())
    navn = lambda s: RULES.allergens[s]["meta"]["name_da"]  # noqa: E731
    return {"allergener": [navn(s) for s in _i_orden(s for _, k in fund for s in k["mangler"])],
            "varer": sorted(({"ean": p.ean, "navn": _visningsnavn(p), "mangler": [navn(s) for s in k["mangler"]], "aftryk": k["aftryk"],
                              "tekst": "" if _er_loes(p.ean) else p.ingredients_text,
                              "mini_url": f"/api/products/{p.ean}/foto/front/{forsider[p.ean]}?mini=1" if p.ean in forsider else None}
                             for p, k in fund), key=lambda v: v["navn"].casefold())}


class SamletIn(BaseModel):
    varer: dict[str, str] = Field(max_length=500)       # stregkode og det aftryk, listen viste


@app.post("/api/nye-allergier")
def svar_samlet(body: SamletIn, user: User = Depends(require_curator), db: Session = Depends(get_session, scope="function")):
    """
    Ja til dem, hun så. Hver vare prøves forfra under sin egen lås: er noget ændret, siden listen
    blev vist, springes den over. Svaret gemmes af confirm(), som er det eneste sted, noget bliver grønt.
    """
    gemt, sprunget = 0, 0
    for ean, aftryk in sorted(body.varer.items()):
        ean = "".join(ch for ch in ean if ch.isascii() and ch.isdigit())[:14]
        p = db.get(Product, ean, with_for_update=True, populate_existing=True)
        fund = _samles(db, user, [ean]) if p is not None else []
        if not fund or fund[0][1]["aftryk"] != aftryk:
            db.rollback()
            sprunget += 1
            continue
        mangler, valg = fund[0][1]["mangler"], _spor_valg(db, user)
        try:
            confirm(ean, ConfirmIn(verdicts=dict.fromkeys(mangler, State.FREE.value), aftryk=_aftryk(p), navn=p.navn_manuelt if _er_loes(ean) else None,
                                   spor={s: valg.get(s, "strict") for s in mangler}, samlet=True, note=SAMLET), user, db)
            gemt += 1
        except HTTPException:
            db.rollback()
            sprunget += 1
    return {"ok": True, "gemt": gemt, "sprunget": sprunget}


def _mangler_aftryk(aktive: set[str], svaret: set[str]) -> str:
    """Hvilke svar manglede, da varen blev fjernet fra listen? Gemmes i
    `ReviewItem.reason`, som kun har 32 tegn, så her er det et aftryk."""
    mangler = ",".join(sorted(aktive - svaret))
    return "fjernet:" + hashlib.sha256(mangler.encode()).hexdigest()[:16]


@app.get("/api/queue")
def queue(
    response: Response,
    # require_curator, ikke require_user: en inviteret bidragyder (contributor)
    # må fotografere en vare, men ikke se familiens arbejdsbunke.
    user: User = Depends(require_curator),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Varerne under »Mangler svar«, nyeste først.

    `mangler` regnes ud af varen, som den er NU — ikke af `reason`, der er
    grunden fra dengang posten blev lagt i køen og ikke opdateres, mens den
    er åben. En vare kan være køet som "maybe_hit" og have fået ændret sin
    opskrift siden.

    Svaret indeholder BEVIDST ingen dom. Listen siger, hvad der mangler at
    blive gjort; hvad varen indeholder, siger kun opslaget (_verdict_rows).

    Siden 0.35.0 er posterne ikke hele listen: alt, »Find vare« viser under
    »Skal tjekkes«, er også med, og det er varer uden navn. Før stod en vare
    dér og ikke her, når kun nogle af allergenerne var besvaret. Kun »Fjern«
    holder en vare ude, til den scannes igen.
    """
    out, fjernede = _koen(db, user.household_id)
    # Så listen kan sige, at der ER noget, den ikke viser. En, der er klaret siden,
    # tæller ikke: »Vis dem igen« ville love noget, der ikke kom.
    response.headers["X-Fjernet"] = str(fjernede)
    return out


def _venter_paa_svar(db: Session, hh_id: int) -> set[str]:
    """Stregkoderne på listen lige nu, til besked.py. Opslag uden login tæller ikke."""
    return {v["ean"] for v in _koen(db, hh_id)[0] if v["tilfoejet"]}


def _koen(db: Session, hh_id: int) -> tuple[list[dict], int]:
    _hent_andres(db)
    try:
        return _koen_nu(db, hh_id)
    finally:
        _slip_listen(db)


def _koen_nu(db: Session, hh_id: int) -> tuple[list[dict], int]:
    hh = db.get(Household, hh_id)
    valg = _husets_spor_valg(db, hh.id)
    alle_poster = db.scalars(
        select(ReviewItem)
        .where(ReviewItem.household_id == hh.id)
        .order_by(ReviewItem.created_at.desc(), ReviewItem.id.desc())
    ).all()
    poster = [i for i in alle_poster if i.status == "pending"]
    har_post = {i.product_ean for i in alle_poster}

    # Ét opslag pr. tabel, ikke ét pr. vare.
    produkter = {p.ean: p for p in db.scalars(select(Product))}
    fotos: dict[str, dict[str, ProductPhoto]] = {}
    egne_fotos: set[str] = set()
    for f in db.scalars(select(ProductPhoto).order_by(ProductPhoto.taget_at, ProductPhoto.id)):
        fotos.setdefault(f.product_ean, {})[f.slags] = f   # det nyeste vinder
        # Et tomt navn (ikke NULL) er arvet fra en familie, der er slettet: fælles, men ikke vores arbejde.
        if f.household_id == hh.id and f.taget_af != "":
            egne_fotos.add(f.product_ean)
    # Samme prøve som `stale` i _verdict_rows.
    aendret: dict[str, set[str]] = {}
    # Listen er en anden end ved bekræftelsen, også hvor dommen står ved magt.
    anden_liste: set[str] = set()
    afgjort: dict[str, set[str]] = {}
    nyt_paa: dict[str, set[str]] = {}
    besvaret: dict[str, dt.datetime] = {}
    domme: dict[str, dict] = {}
    for v, slug in db.execute(
        select(Verdict, Allergen.slug)
        .join(Allergen, Allergen.id == Verdict.allergen_id)
        .where(
            Verdict.household_id == hh.id,
            Verdict.basis == Basis.MANUAL.value,
        )
    ):
        domme.setdefault(v.product_ean, {})[slug] = v
        besvaret[v.product_ean] = max(v.decided_at, besvaret.get(v.product_ean, v.decided_at))
        p = produkter.get(v.product_ean)
        if p is not None and (v.modsagt or v.ingredients_hash != p.ingredients_hash):
            anden_liste.add(v.product_ean)
        if p is not None and _foraeldet(v, slug, p, valg):
            aendret.setdefault(v.product_ean, set()).add(slug)
        elif p is not None and _nyt_paa_billedet(db, p, slug, v, valg):
            nyt_paa.setdefault(v.product_ean, set()).add(slug)
        elif v.state in (State.FREE.value, State.CONTAINS.value) and not (
                p is not None and _spor_vejer(v, slug, p, valg)):
            afgjort.setdefault(v.product_ean, set()).add(slug)
    prof = db.scalar(select(Profile).where(Profile.household_id == hh.id))
    aktive = set(_active_slugs(db, prof.id)) if prof else set(RULES.allergens)
    aktive &= set(RULES.allergens)      # en regel kan være taget ud af filen

    # Før 0.35.0 skrev »Fjern« det samme som et svar, og det gjorde en gemt tekst
    # også. De kan ikke skelnes, så de kommer på listen én gang til.
    #
    # »Fjern« gælder det, der manglede DENGANG. Slår familien et allergen til, er det
    # et nyt spørgsmål, og så er varen på listen igen. Før blev syv varer væk herfra,
    # mens de stod under »Skal tjekkes« og manglede svar om nødder. En fjernelse fra
    # før 0.37.1 har intet aftryk og gælder kun navn og forside.
    fjernet = {i.product_ean for i in alle_poster if i.status == "fjernet"
               and (aktive <= afgjort.get(i.product_ean, set())
                    or i.reason == _mangler_aftryk(aktive, afgjort.get(i.product_ean, set())))}

    from .ocr_klient import billedfejl

    mappe = _billedmappe()

    def fejl_paa_billedet(ean: str) -> str:
        """Kan det nyeste billede af ingredienserne ikke læses, skal det tages om (0.54.0)."""
        dekl = fotos.get(ean, {}).get("deklaration")
        return "" if dekl is None or _er_loes(ean) else billedfejl(mappe / dekl.fil) or ""

    def ville_staa_her(ean: str) -> bool:
        p = produkter.get(ean)
        if p is None or not (_visningsnavn(p) or "").strip():
            return True
        if not aktive <= afgjort.get(ean, set()):
            # En rød vare er ikke under »Skal tjekkes« og kommer ikke på listen.
            return aggregate(_verdict_rows(db, hh.id, p, sorted(aktive), domme.get(ean, {}), valg)[1]) in (
                "caution", "unverified")
        return fejl_paa_billedet(ean) == "ulaeseligt" or (
            KRAEV_FORSIDE and not _er_loes(ean) and "front" not in fotos.get(ean, {}) and all(
                domme[ean][s].state == State.FREE.value for s in aktive))

    paa_listen = {i.product_ean for i in poster}

    def roert(ean: str) -> bool:
        # Billederne er fælles, men en anden families varer hører ikke til på listen her.
        return ean in har_post or ean in besvaret or ean in egne_fotos

    # Før 0.74.0 oprettede et opslag uden login også en vare. Dem kan der være mange
    # af, og listen hentes efter hver scanning, så kun de nyeste bliver dømt.
    # En anden families varer er heller ikke vores.
    andres = {*db.scalars(select(ReviewItem.product_ean).where(ReviewItem.household_id != hh.id)),
              *db.scalars(select(Verdict.product_ean).where(Verdict.household_id != hh.id))}
    fremmede = sorted((p for p in produkter.values() if not roert(p.ean) and not _er_loes(p.ean)
                       and p.ean not in andres and p.ean not in fotos),      # uden login kan ingen sende et billede
                      key=lambda p: p.fetched_at or dt.datetime.min, reverse=True)[:30] if hh.id == default_household(db).id else []
    for p in [*(p for p in produkter.values() if roert(p.ean)), *fremmede] if aktive else ():
        if (p.ean in fjernet or p.ean in paa_listen
                or aktive <= afgjort.get(p.ean, set())):
            continue
        # Samme dom som i »Find vare«, så de to lister ikke kan være uenige.
        if aggregate(_verdict_rows(db, hh.id, p, sorted(aktive), domme.get(p.ean, {}), valg)[1]) in (
                "caution", "unverified"):
            # Aldrig gemt: kun formen er lånt.
            poster.append(ReviewItem(product_ean=p.ean, reason="uafklaret",
                                     created_at=besvaret.get(p.ean) or p.fetched_at or p.updated_at
                                     or now().replace(tzinfo=None)))
    # Frugt og grønt uden stregkode ligger der fra start og skal svares som alt andet
    # (0.45.0). Sidst på listen: en vare, nogen lige har scannet, er det, der haster.
    med = {i.product_ean for i in poster}
    slugs, husket = tuple(sorted(aktive)), frozenset(valg.items())
    for p in sorted((p for p in produkter.values() if _er_loes(p.ean)), key=lambda p: p.ean) if aktive else ():
        if (p.ean in med or p.ean in fjernet or not p.navn_manuelt or aktive <= afgjort.get(p.ean, set())
                or (_loes_er_roed(p.navn_manuelt, slugs, husket) if not domme.get(p.ean) else
                    aggregate(_verdict_rows(db, hh.id, p, list(slugs), domme[p.ean], valg)[1]) == "unsafe")):
            continue
        poster.append(ReviewItem(product_ean=p.ean, reason="frugt", created_at=FRUGT_DATO))

    def plads(i: ReviewItem) -> dt.datetime:
        """
        Varens tid på listen må ikke ændre sig, fordi nogen ÅBNER den. Varer, der var lagt
        ind med billeder, fik »lige nu«, til de blev åbnet, og faldt så ned under resten: en
        halv snes ubesvarede varer så ud til at være forsvundet (0.57.0).
        """
        if i.reason not in ("no_ingredients", "maybe_hit", "uafklaret"):
            return i.created_at                 # nogen har gjort noget: det er nyt
        if svaret := besvaret.get(i.product_ean):
            return svaret
        if egne := fotos.get(i.product_ean):
            return max(f.taget_at for f in egne.values())
        p = produkter.get(i.product_ean)
        return min(i.created_at, p.fetched_at) if p is not None and p.fetched_at else i.created_at

    tid = {i.product_ean: plads(i) for i in poster}
    poster.sort(key=lambda i: (tid[i.product_ean], i.product_ean), reverse=True)

    out = []
    for item in poster:
        ean = item.product_ean
        # Et menneske har allerede taget stilling til alt, familien tjekker
        # for. scan() køer en vare UDEN ingrediensliste ved hvert opslag,
        # også en bekræftet — så uden det her kom en vare, der blev
        # bekræftet fra et billede, tilbage på listen i samme øjeblik.
        # Posten lukkes ikke: slås et nyt allergen til, mangler den igen.
        egne = fotos.get(ean, {})
        dekl = egne.get("deklaration")
        # Dagplejeren har sendt et nyt billede af en vare, der er bekræftet.
        nyt_foto = (item.reason == "nyt_foto" and dekl is not None
                    and ean in besvaret and dekl.taget_at > besvaret[ean])
        alt_svaret = bool(aktive) and aktive <= afgjort.get(ean, set())
        if alt_svaret and not nyt_foto:
            continue
        p = produkter.get(ean)
        vis = egne.get("front") or dekl
        har_tekst = bool(p and (p.ingredients_text or "").strip())
        mangler = (
            # Kun allergener, familien stadig tjekker for: en gammel dom om
            # et fravalgt allergen er ikke noget, der mangler svar på.
            "opskrift_aendret" if aendret.get(ean, set()) & aktive
            else "nyt_billede" if (fejl := fejl_paa_billedet(ean))
            else "nyt_foto" if alt_svaret or nyt_paa.get(ean, set()) & aktive
            else "bekraeftelse" if har_tekst
            else "ingrediensliste"
        )
        out.append(
            {
                "ean": ean,
                "reason": item.reason,
                "created_at": tid[ean].isoformat(timespec="seconds") + "Z",
                "name": _visningsnavn(p) if p else None,
                "brand": p.brand if p else None,
                "has_ingredients": har_tekst,
                "mangler": mangler,
                "deklaration_foto_at": (
                    dekl.taget_at.isoformat(timespec="seconds") + "Z" if dekl else None
                ),
                # Er opskriften ændret, kan billedet være af den GAMLE pakke
                # — appen ved det ikke, og så må den ikke sige, at det er nok.
                # Her tæller ALLE ændrede domme, også om fravalgte allergener:
                # de viser stadig, at opskriften er en anden.
                # En frugt har ingen pakke at vente på.
                # Og et billede, ingen kan læse, er heller ikke nok.
                "kan_goeres_nu": (dekl is not None or _er_loes(ean)) and ean not in anden_liste and mangler != "nyt_billede",
                "billedfejl": fejl if mangler == "nyt_billede" else None,
                "loes": _er_loes(ean),
                "mini_url": (
                    f"/api/products/{ean}/foto/{vis.slags}/{vis.id}?mini=1" if vis else None
                ),
                # Slået op af nogen uden login og ellers urørt. En fremmed må
                # ikke kunne fylde arbejdsbunken, så de står for sig.
                "tilfoejet": roert(ean) or _er_loes(ean),
            }
        )

    # Bedt om et gentjek. Svaret står ved magt, til en har set på det. Også en, der var fjernet:
    # det er et nyt spørgsmål.
    bedt: dict[str, list[dict]] = {}
    for g, navn in db.execute(select(Gentjek, User.name).join(User, User.id == Gentjek.fra_user_id)
                              .where(Gentjek.household_id == hh.id).order_by(Gentjek.id)):
        bedt.setdefault(g.product_ean, []).append(
            {"id": g.id, "af": navn, "tekst": g.tekst, "at": g.created_at.isoformat(timespec="seconds") + "Z"})
    med = {v["ean"] for v in out}
    for ean, g in bedt.items():
        p = produkter.get(ean)
        if p is None or ean in med:
            continue
        egne = fotos.get(ean, {})
        dekl = egne.get("deklaration")
        vis = egne.get("front") or dekl
        out.append({
            "ean": ean, "reason": "gentjek", "mangler": "gentjek", "name": _visningsnavn(p), "brand": p.brand,
            "kan_goeres_nu": dekl is not None or _er_loes(ean), "tilfoejet": True, "svaret": True, "billedfejl": None,
            "loes": _er_loes(ean), "created_at": g[-1]["at"], "has_ingredients": bool((p.ingredients_text or "").strip()),
            "deklaration_foto_at": dekl.taget_at.isoformat(timespec="seconds") + "Z" if dekl else None,
            "mini_url": f"/api/products/{ean}/foto/{vis.slags}/{vis.id}?mini=1" if vis else None,
        })

    # Svaret, men billedet af ingredienserne kan ikke læses. Svaret står ved magt.
    med = {v["ean"] for v in out}
    for ean in sorted(besvaret):
        p = produkter.get(ean)
        if p is None or ean in med or ean in fjernet or not (_visningsnavn(p) or "").strip() or fejl_paa_billedet(ean) != "ulaeseligt":
            continue
        egne = fotos[ean]
        vis = egne.get("front") or egne["deklaration"]
        out.append({
            "ean": ean, "reason": "daarligt_billede", "mangler": "nyt_billede", "billedfejl": "ulaeseligt", "name": _visningsnavn(p),
            "brand": p.brand, "kan_goeres_nu": False, "tilfoejet": True, "svaret": True,
            "created_at": besvaret[ean].isoformat(timespec="seconds") + "Z",
            "has_ingredients": bool((p.ingredients_text or "").strip()),
            "deklaration_foto_at": egne["deklaration"].taget_at.isoformat(timespec="seconds") + "Z",
            "mini_url": f"/api/products/{ean}/foto/{vis.slags}/{vis.id}?mini=1",
        })

    # Svaret fri før 0.36.0, hvor forsiden ikke var et krav. De bliver ved med at
    # være grønne, men skal have et billede, næste gang pakken er i huset.
    med = {v["ean"] for v in out}
    fri = {ean for ean, d in domme.items()
           if aktive and aktive <= afgjort.get(ean, set())
           and all(d[s].state == State.FREE.value for s in aktive)}
    for ean in sorted(fri) if KRAEV_FORSIDE else ():
        p = produkter.get(ean)
        egne = fotos.get(ean, {})
        # Uden navn: den står allerede under »Mangler navn«, én ting ad gangen.
        if p is None or _er_loes(ean) or ean in med or ean in fjernet or "front" in egne or not (_visningsnavn(p) or "").strip():
            continue
        dekl = egne.get("deklaration")
        out.append({
            "ean": ean, "reason": "uden_forside", "mangler": "forside", "name": _visningsnavn(p),
            "brand": p.brand, "kan_goeres_nu": False, "tilfoejet": True,
            "created_at": besvaret[ean].isoformat(timespec="seconds") + "Z",
            "has_ingredients": bool((p.ingredients_text or "").strip()), "deklaration_foto_at": None,
            "mini_url": f"/api/products/{ean}/foto/deklaration/{dekl.id}?mini=1" if dekl else None,
        })

    # Besvaret, men uden navn: den kan ikke søges frem i »Find vare«.
    med = {v["ean"] for v in out}
    for p in produkter.values():
        egne = fotos.get(p.ean, {})
        if ((_visningsnavn(p) or "").strip() or p.ean in med or p.ean in fjernet
                or not (p.ean in besvaret or egne)):
            continue
        vis = egne.get("front") or egne.get("deklaration")
        out.append({
            "ean": p.ean, "reason": "uden_navn", "mangler": "navn", "name": None,
            "brand": p.brand, "kan_goeres_nu": False, "tilfoejet": True,
            "created_at": (besvaret.get(p.ean) or vis.taget_at).isoformat(timespec="seconds") + "Z",
            "has_ingredients": bool((p.ingredients_text or "").strip()),
            "deklaration_foto_at": None,
            "mini_url": f"/api/products/{p.ean}/foto/{vis.slags}/{vis.id}?mini=1" if vis else None,
            # Uden billede er det teksten, varen kan kendes på.
            "tekst": " ".join((p.ingredients_text or "").split())[:90],
        })
    # Til siden, der kan vise listen hylde for hylde. Det uden stregkode er en lang liste for sig.
    hylder = [*GRUPPER, ANDET]
    for v in out:
        p = produkter.get(v["ean"])
        v["gentjek"] = bedt.get(v["ean"], [])
        v["gruppe"] = _hylde(p) if p is not None else ANDET
        v["hylde_nr"] = len(hylder) if _er_loes(v["ean"]) else hylder.index(v["gruppe"])
    return out, sum(ville_staa_her(e) for e in fjernet)


@app.post("/api/queue/{ean}/fjern")
def fjern_fra_koe(
    ean: str,
    til: int = Query(0, ge=0, le=2**31 - 1),
    bruger: User = Depends(require_curator),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Tag en vare af »Mangler svar« uden at afgøre den — en fejlscanning,
    eller en pakke, der for længst er smidt ud.

    Rører ingen dom, intet foto og ingen varedata: varen er præcis lige så
    uafklaret som før. Scannes den igen, genåbner _queue() posten.
    """
    ean = "".join(ch for ch in ean if ch.isdigit())
    hh = _hus(db, bruger)
    item = db.scalar(
        select(ReviewItem).where(
            ReviewItem.household_id == hh.id,
            ReviewItem.product_ean == ean,
        )
    )
    # En vare kan stå på listen uden en post (se queue()). Findes den slet ikke,
    # er der intet at huske.
    if item is None and db.get(Product, ean) is not None:
        item = ReviewItem(household_id=hh.id, product_ean=ean, reason="uafklaret",
                          created_at=now().replace(tzinfo=None))
        db.add(item)
    # Allerede væk er ikke en fejl: den anden voksne kan have nået det først.
    if item is not None:
        prof = db.scalar(select(Profile).where(Profile.household_id == hh.id))
        aktive = (set(_active_slugs(db, prof.id)) if prof else set(RULES.allergens)) & set(RULES.allergens)
        p, valg = db.get(Product, ean), _husets_spor_valg(db, hh.id)
        svaret = {slug for v, slug in db.execute(
            select(Verdict, Allergen.slug).join(Allergen, Allergen.id == Verdict.allergen_id)
            .where(Verdict.household_id == hh.id, Verdict.product_ean == ean,
                   Verdict.basis == Basis.MANUAL.value,
                   Verdict.state.in_((State.FREE.value, State.CONTAINS.value))))
            if p is not None and not _foraeldet(v, slug, p, valg) and not _spor_vejer(v, slug, p, valg)
            and _nyt_paa_billedet(db, p, slug, v, valg) is None}
        item.reason = _mangler_aftryk(aktive, svaret)
        item.status = "fjernet"
        if _luk_gentjek(db, hh.id, ean, til):
            _log(db, hh.id, ean, bruger, "gentjek_fjernet")
        item.resolved_at = now().replace(tzinfo=None)
        db.commit()
    return {"ok": True}


@app.post("/api/queue/gendan")
def gendan_koe(user: User = Depends(require_curator), db: Session = Depends(get_session, scope="function")):
    """Fortryd »Fjern« for dem alle. Mangler en vare intet, kommer den ikke igen."""
    antal = 0
    for item in db.scalars(select(ReviewItem).where(
            ReviewItem.household_id == _hus(db, user).id, ReviewItem.status == "fjernet")):
        # Ikke »pending«: det ville sætte en besvaret vare på listen uden grund. Men
        # en ukendt stregkode har ingen vare bag sig, så posten er alt, hvad der er.
        item.status = "done" if db.get(Product, item.product_ean) is not None else "pending"
        antal += 1
    db.commit()
    return {"ok": True, "antal": antal}


@app.get("/api/allergens")
def allergens():
    return [
        {
            "slug": s,
            "name": r["meta"]["name_da"],
            "eu14": bool(r["meta"].get("eu14")),
            "note": (r["meta"].get("note") or "").strip(),
            "n_contains": len(r["contains"]),
            "n_maybe": len(r["maybe"]),
            "n_exclude": len(r["exclude"]),
        }
        for s, r in RULES.allergens.items()
    ]


# --------------------------------------------------------------------------
# Auth. Læsning kræver intet — kun bekræftelser gør.
# --------------------------------------------------------------------------


INGEN_BRUGER = hash_password(secrets.token_urlsafe(24))


class LoginIn(BaseModel):
    email: str
    password: str


@app.post("/api/auth/login")
def login(
    body: LoginIn,
    request: Request,
    response: Response,
    db: Session = Depends(get_session, scope="function"),
):
    mail = body.email.strip().lower()
    ip = afsender(request)

    # Spærren rammer FØR argon2 overhovedet kører — den er både
    # gætte-spærren og loftet på RAM-forbruget. Den er nøglet på
    # afsenderen, ikke på mailadressen: en fremmed skal ikke kunne låse
    # familien ude af deres egen app ved at gætte forkert på deres mail.
    tilbage = tag_forsoeg(ip)
    if tilbage:
        raise HTTPException(
            429, f"For mange forsøg. Prøv igen om {tilbage // 60 + 1} minutter."
        )

    user = db.scalar(select(User).where(User.email == mail))
    # Samme svar uanset om mailen findes — ellers kan man opremse brugere. Og
    # samme TID: uden det falske tjek svarede en ukendt mail seks gange så hurtigt.
    if user is None or not user.active or not user.password_hash:
        verify_password(INGEN_BRUGER, body.password)
        raise HTTPException(401, "Forkert mail eller adgangskode.")
    if not verify_password(user.password_hash, body.password):
        raise HTTPException(401, "Forkert mail eller adgangskode.")
    forsoeg_lykkedes(ip)

    # Har hun slået telefonens login til, er adgangskoden kun halvdelen. Også hvis nøglen hører til en
    # anden adresse: ellers var det nok at nå serveren uden om den rigtige.
    if noegler := db.scalars(select(Telefonlogin).where(Telefonlogin.user_id == user.id)).all():
        her = [n.nummer for n in noegler if n.rp_id == telefonlogin.vaert(request)]
        if not her:
            raise HTTPException(403, "Log ind på appens almindelige adresse. Telefonens login virker kun dér.")
        return {"telefon": telefonlogin.til_login(request, user.id, her)}

    # Det forrige login på den her telefon slutter her. Ellers kunne et forsinket
    # svar fra /api/auth/me lægge dets cookie tilbage oven på den nye.
    revoke_session(db, request.cookies.get(COOKIE))
    # Fik hun en ny adgangskode, mens den gamle blev tjekket (det tager et øjeblik), er
    # svaret ovenfor forældet, og så må det ikke blive til et login.
    tjekket = user.password_hash
    db.refresh(user, with_for_update=True)
    if user.password_hash != tjekket or not user.active:
        db.rollback()
        raise HTTPException(401, "Forkert mail eller adgangskode.")
    # Siges først, når adgangskoden var rigtig: ellers røbede svaret, at mailen findes.
    if user.midlertidig_til is not None and user.midlertidig_til < now().replace(tzinfo=None):
        db.rollback()
        raise HTTPException(403, "Den midlertidige adgangskode virker ikke mere. Bed om en ny.")
    token = issue_session(db, user, request.headers.get("user-agent"))
    _saet_cookie(response, token, SESSION_DAYS * 86400)
    return {"name": user.name, "email": user.email, "role": user.role}


def _saet_cookie(response: Response, token: str, sekunder: int) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=sekunder,
        httponly=True,
        samesite="lax",
        # Kun over HTTPS når appen står bag en proxy. Sæt COOKIE_SECURE=0 for rent LAN.
        secure=os.getenv("COOKIE_SECURE", "1") == "1",
        path="/",
    )


@app.post("/api/auth/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_session, scope="function")):
    revoke_session(db, request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@app.post("/api/auth/logout-alle")
def logout_alle(
    response: Response, user: User = Depends(require_user), db: Session = Depends(get_session, scope="function")
):
    """Log MIG ud alle steder. Rører ikke andres logins."""
    antal = revoke_alle(db, user)
    db.execute(delete(Invitation).where(Invitation.fra_user_id == user.id))        # den, der har telefonen, kan have lavet et link
    # En telefon, der er blevet væk, skal heller ikke have besked.
    db.execute(delete(BeskedModtager).where(BeskedModtager.user_id == user.id))
    db.commit()
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True, "antal": antal}


class BeskedIn(BaseModel):
    adresse: str = Field(max_length=1000)
    p256dh: str = Field(max_length=120)
    auth: str = Field(max_length=40)


@app.get("/api/besked")
def besked_noegle(_: User = Depends(require_curator)):
    """Appens offentlige nøgle. Telefonen skal bruge den for at sige ja."""
    return {"noegle": besked.offentlig_noegle()}


@app.post("/api/besked")
def besked_til(body: BeskedIn, user: User = Depends(require_curator), db: Session = Depends(get_session, scope="function")):
    """
    Slå besked til på den her telefon. Kun familien: en bidragyder kan ikke svare på
    noget. Rollen prøves igen, hver gang der sendes.
    """
    if not besked.tilladt(body.adresse):
        raise HTTPException(400, "ukendt beskedtjeneste")
    if not besked.gyldig(body.p256dh, body.auth):
        raise HTTPException(400, "telefonens nøgle ser ikke rigtig ud")
    # Låst i samme orden som i saet_rettigheder(), først brugeren og så beskederne, og
    # prøvet igen: fjernes adgangen netop nu, må der ikke blive en telefon tilbage.
    db.refresh(user, with_for_update=True)
    if not user.active or user.role not in ("curator", "admin"):
        db.rollback()
        raise HTTPException(403, "Kun familien kan få besked.")
    # Er adressen død hos beskedtjenesten, hjælper det ikke at melde den til igen. Telefonen
    # skal lave en ny (fornyBesked() i siden).
    if db.scalar(select(BeskedModtager.doed_at).where(BeskedModtager.adresse == body.adresse)) is not None:
        db.rollback()
        return {"ok": True, "noegle": besked.offentlig_noegle(), "doed": True}
    # Den samme telefon kan være logget ind som en anden nu.
    db.execute(delete(BeskedModtager).where(BeskedModtager.adresse == body.adresse))
    db.add(BeskedModtager(user_id=user.id, adresse=body.adresse, p256dh=body.p256dh, auth=body.auth,
                          created_at=now().replace(tzinfo=None)))
    db.flush()
    mine = db.scalars(select(BeskedModtager.id).where(BeskedModtager.user_id == user.id)
                      .order_by(BeskedModtager.doed_at.is_not(None), BeskedModtager.id.desc())).all()      # de døde ryger først
    if len(mine) > besked.MAKS_PR_BRUGER:
        db.execute(delete(BeskedModtager).where(BeskedModtager.id.in_(mine[besked.MAKS_PR_BRUGER:])))
    try:
        db.commit()
    except IntegrityError:      # to tryk på én gang: den anden nåede det
        db.rollback()
    return {"ok": True, "noegle": besked.offentlig_noegle()}


class AdresseIn(BaseModel):
    adresse: str = Field(max_length=1000)


@app.post("/api/besked/fra")
def besked_fra(body: AdresseIn, user: User = Depends(require_user), db: Session = Depends(get_session, scope="function")):
    db.execute(delete(BeskedModtager).where(
        BeskedModtager.adresse == body.adresse, BeskedModtager.user_id == user.id))
    db.commit()
    return {"ok": True}


@app.post("/api/besked/proev")
def besked_proev(body: AdresseIn, user: User = Depends(require_curator), db: Session = Depends(get_session, scope="function")):
    """Send en prøve til den her telefon, så man ved, at det virker."""
    m = db.scalar(select(BeskedModtager).where(
        BeskedModtager.adresse == body.adresse, BeskedModtager.user_id == user.id, BeskedModtager.doed_at.is_(None)))
    if m is None:
        raise HTTPException(404, "telefonen er ikke tilmeldt")
    db.expunge(m)
    db.close()          # beskedtjenesten kan være langsom; hold ikke forbindelsen imens
    svar = besked.send(m, {"proev": True})
    if svar == "væk":
        db.execute(update(BeskedModtager).where(BeskedModtager.id == m.id).values(doed_at=now().replace(tzinfo=None)))
        db.commit()
    return {"sendt": svar == "sendt"}


@app.get("/api/auth/me")
def me(
    request: Request,
    response: Response,
    raa_bruger: User | None = Depends(logget_ind_som),
    user: User | None = Depends(current_user),
    db: Session = Depends(get_session, scope="function"),
):
    """Hvem er jeg? Appen spørger, hver gang den åbnes eller vågner, så det er også
    her, et login bliver fornyet."""
    if user is None and raa_bruger is not None:
        response.headers["Cache-Control"] = "no-store"
        if raa_bruger.midlertidig_til < now().replace(tzinfo=None):
            return {"authenticated": False}     # der er intet at vælge mere
        return {"authenticated": False, "skal_vaelge": True, "name": raa_bruger.name}
    if user is None:
        return {"authenticated": False}
    svar = {
        "authenticated": True,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "ejer": _er_ejer(db, user),       # må slette en vare for alle
        "telefonlogin": db.scalar(select(Telefonlogin.id).where(Telefonlogin.user_id == user.id).limit(1)) is not None,
        "mangler_telefonlogin": mangler_telefonlogin(db, user),
        "source": user.source,
        "kraev_forside": KRAEV_FORSIDE,
    }
    raa = request.cookies.get(COOKIE)
    # Svaret kan have en login-cookie med, så ingen må gemme det.
    response.headers["Cache-Control"] = "no-store"
    if sekunder := forny_session(db, raa, user):
        _saet_cookie(response, raa, sekunder)
    return svar


def _stadig_admin(request: Request, db: Session, admin_id: int, ogsaa: int | None = None) -> User:
    """
    Er det STADIG en administrator, der spørger? Prøven i require_admin er op til fem
    sekunder gammel, når adgangskoden er slået op på nettet, og blev hun lukket ude
    imens, må det, hun havde i gang, ikke lykkes: så kunne den, der havde stjålet
    hendes login, nå at lave sig et nyt.

    Rækkerne låses, i samme orden hver gang, så to nulstillinger ikke venter på hinanden.
    """
    db.expire_all()
    db.scalars(select(User).where(User.id.in_({admin_id, ogsaa or admin_id})).order_by(User.id)
               .with_for_update()).all()
    nu = current_user(request, db)
    if nu is None or nu.id != admin_id:
        db.rollback()
        raise HTTPException(401, "Du er blevet logget ud. Intet er ændret.")
    if nu.role != "admin":
        db.rollback()
        raise HTTPException(403, "Du er ikke administrator længere. Intet er ændret.")
    return nu


class NewUserIn(BaseModel):
    email: str
    name: str
    password: str
    role: str = "curator"


@app.post("/api/auth/users")
def create_user(
    body: NewUserIn,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Opretter en bruger. Adgangskoden tjekkes mod Have I Been Pwned med
    k-anonymitet, så genbrugte kodeord bliver afvist uden at kodeordet
    nogensinde forlader maskinen. Se auth.py.

    Dette ER invitationen — der er intet token, intet link. Admin sætter
    adgangskoden og giver den videre til den inviterede, ligesom med
    `python -m app.cli adduser`.
    """
    from .auth import hash_password

    if body.role not in GYLDIGE_ROLLER:
        raise HTTPException(400, f"ukendt rolle: {body.role}")
    admin_id = admin.id
    asyncio.run(validate_new_password(body.password))
    _stadig_admin(request, db, admin_id)
    if db.scalar(select(User).where(User.email == body.email.lower())):
        raise HTTPException(409, "Den mail findes allerede.")
    hh = _hus(db, admin)
    db.add(
        User(
            household_id=hh.id,
            email=body.email.strip().lower(),
            name=body.name.strip(),
            password_hash=hash_password(body.password),
            role=body.role,
            source="local",
            ejer=False,         # det giver kun en, der selv er det, se saet_rettigheder()
        )
    )
    db.commit()
    return {"ok": True}


# ---------- telefonens login (0.68.0), se telefonlogin.py ----------
MAKS_TELEFONLOGIN = 10


@app.post("/api/auth/telefon/start")
def telefon_start(request: Request):
    """Log ind uden at skrive noget. Siger intet om, hvem der har en konto: telefonen ved selv, hvem den er til."""
    if tilbage := spaerret(afsender(request)):
        raise HTTPException(429, f"For mange forsøg. Prøv igen om {tilbage // 60 + 1} minutter.")
    return telefonlogin.til_login(request)


class TelefonIndIn(BaseModel):
    id: str = Field(min_length=20, max_length=1400)
    klientdata: str = Field(max_length=4000)
    telefondata: str = Field(max_length=4000)
    underskrift: str = Field(max_length=2000)


@app.post("/api/auth/telefon/ind")
def telefon_ind(body: TelefonIndIn, request: Request, response: Response, db: Session = Depends(get_session, scope="function")):
    ip = afsender(request)
    if tilbage := spaerret(ip):
        raise HTTPException(429, f"For mange forsøg. Prøv igen om {tilbage // 60 + 1} minutter.")
    n = db.scalar(select(Telefonlogin).where(Telefonlogin.nummer == body.id))
    if n is None:
        forsoeg_fejlede(ip)
        raise HTTPException(401, "Telefonens login er nulstillet. Log ind med mail og adgangskode, og slå det til igen.")
    user_id, nr = n.user_id, n.id
    # Brugeren låses, og nøglen hentes igen: bliver login nulstillet nu, må det her ikke nå at lave et.
    user = db.get(User, user_id, with_for_update=True, populate_existing=True)
    n = db.get(Telefonlogin, nr, populate_existing=True)
    if user is None or not user.active or n is None:
        forsoeg_fejlede(ip)
        raise HTTPException(401, "Den konto kan ikke logge ind.")
    try:
        n.taeller = telefonlogin.tjek_ind(body.klientdata, body.telefondata, body.underskrift, offentlig=n.offentlig, alg=n.alg,
                                          rp_id=n.rp_id, taeller=n.taeller, user_id=user.id)
    except HTTPException as e:
        if e.status_code == 401:
            forsoeg_fejlede(ip)
        raise
    forsoeg_lykkedes(ip)
    if user.midlertidig_til is not None and user.midlertidig_til < now().replace(tzinfo=None):
        raise HTTPException(403, "Den midlertidige adgangskode virker ikke mere. Bed om en ny.")
    n.brugt_at = now().replace(tzinfo=None)
    # Uden commit: revoke_session() ville slippe låsen, før det nye login er lavet.
    if gammel := request.cookies.get(COOKIE):
        db.execute(delete(SessionToken).where(SessionToken.token_hash == _hash_token(gammel)))
    _saet_cookie(response, issue_session(db, user, request.headers.get("user-agent")), SESSION_DAYS * 86400)
    return {"name": user.name, "email": user.email, "role": user.role}


@app.get("/api/auth/telefoner")
def telefoner(user: User = Depends(require_user), db: Session = Depends(get_session, scope="function")):
    return [{"id": n.id, "navn": n.navn, "siden": n.created_at.isoformat(timespec="seconds") + "Z",
             "brugt": n.brugt_at.isoformat(timespec="seconds") + "Z" if n.brugt_at else None}
            for n in db.scalars(select(Telefonlogin).where(Telefonlogin.user_id == user.id).order_by(Telefonlogin.id))]


class TelefonStartIn(BaseModel):
    password: str = Field(max_length=200)


def _koden_igen(request: Request, user: User, kode: str | None) -> None:
    """Er det stadig ejeren, der sidder med telefonen? Til det, der ellers kunne lukke ejeren ude for altid."""
    spand = f"{afsender(request)}#kode"
    if tilbage := tag_forsoeg(spand):
        raise HTTPException(429, f"For mange forsøg. Prøv igen om {tilbage // 60 + 1} minutter.")
    if not verify_password(user.password_hash or INGEN_BRUGER, kode or ""):
        raise HTTPException(400, "Adgangskoden er forkert.")
    forsoeg_lykkedes(spand)


@app.post("/api/auth/telefoner/start")
def ny_telefon_start(body: TelefonStartIn, request: Request, user: User = Depends(require_user), db: Session = Depends(get_session, scope="function")):
    """Adgangskoden igen: ellers kunne den, der låner en åben telefon, give sig selv en nøgle for altid."""
    if user.source != "local" or not user.password_hash:
        raise HTTPException(400, "Din konto logger ind på en anden måde.")
    _koden_igen(request, user, body.password)
    kendte = db.scalars(select(Telefonlogin.nummer).where(Telefonlogin.user_id == user.id)).all()
    if len(kendte) >= MAKS_TELEFONLOGIN:
        raise HTTPException(400, "Der er for mange. Fjern en, du ikke bruger mere, først.")
    haandtag = hashlib.sha256(f"allergiscan:{user.id}:{user.created_at.isoformat()}".encode()).digest()[:16]
    return telefonlogin.til_ny(user.id, user.name, user.email, haandtag, list(kendte), request)


class NyTelefonIn(BaseModel):
    id: str = Field(min_length=20, max_length=1400)
    klientdata: str = Field(max_length=4000)
    telefondata: str = Field(max_length=4000)
    offentlig: str = Field(max_length=2000)
    alg: int
    navn: str = Field(default="", max_length=60)


@app.post("/api/auth/telefoner")
def ny_telefon(body: NyTelefonIn, request: Request, user: User = Depends(require_user), db: Session = Depends(get_session, scope="function")):
    user_id = user.id
    nummer, taeller = telefonlogin.tjek_ny(request, user_id, body.id, body.klientdata, body.telefondata, body.offentlig, body.alg)
    # Nulstilles login i samme øjeblik, er det her login lukket, og så må det ikke efterlade en nøgle.
    db.expire_all()
    db.get(User, user_id, with_for_update=True)
    user = current_user(request, db)
    if user is None or user.id != user_id:
        raise HTTPException(401, "Du er blevet logget ud.")
    db.add(Telefonlogin(user_id=user_id, nummer=nummer, offentlig=body.offentlig, alg=body.alg, rp_id=telefonlogin.vaert(request), taeller=taeller,
                        navn=_rent_navn(body.navn) or "Telefon", created_at=now().replace(tzinfo=None)))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Den telefon er allerede slået til.") from None
    return {"ok": True}


@app.delete("/api/auth/telefoner/{id_}")
def fjern_telefon(id_: int, body: TelefonStartIn, request: Request, user: User = Depends(require_user), db: Session = Depends(get_session, scope="function")):
    """Adgangskoden igen: ellers kunne den, der låner en åben telefon, slå ejerens login fra."""
    _koden_igen(request, user, body.password)
    if 0 < id_ < 2**31:
        db.execute(delete(Telefonlogin).where(Telefonlogin.id == id_, Telefonlogin.user_id == user.id))
        db.commit()
    return {"ok": True}


class AdgangskodeIn(BaseModel):
    password: str = Field(max_length=200)
    nuvaerende: str | None = Field(default=None, max_length=200)     # til sin egen, når telefonens login er slået til


def _saet_andre_paa_vent(db: Session, u: User, hh_id: int) -> None:
    """
    Den, der nulstiller, kender den midlertidige kode og kunne logge ind som hende. Så kontoen hører nu
    til den familie, der nulstillede, og de andre ser det og siger ja, før den ser deres barn igen.
    """
    medlem = {x.household_id: x for x in db.scalars(select(Medlem).where(Medlem.user_id == u.id))}
    if not medlem:
        return
    for x in medlem.values():
        x.afventer = True
    if hh_id != u.household_id and hh_id in medlem:
        db.delete(medlem[hh_id])
        db.flush()
        db.add(Medlem(user_id=u.id, household_id=u.household_id, created_at=now().replace(tzinfo=None), afventer=True))
        u.household_id = hh_id
    db.execute(delete(PersonValg).where(PersonValg.user_id == u.id))


@app.post("/api/auth/users/{user_id}/adgangskode")
def ny_adgangskode(
    user_id: int,
    body: AdgangskodeIn,
    request: Request,
    response: Response,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Giv en bruger en ny adgangskode, når den gamle er glemt eller i forkerte hænder.
    Samme krav som til en ny bruger, og samme vej videre: admin giver den selv til
    brugeren. Den gamle kan ikke ses, heller ikke af en admin.

    Alle brugerens logins slutter, og det gør beskederne til hendes telefoner også:
    ellers var den, der kendte den gamle, stadig inde.

    Til en ANDEN er den midlertidig: den bliver sendt i en mail, så hun skal vælge sin
    egen, før hun kan andet, og efter tre dage virker den ikke. Er det admins egen,
    er den bare ny, og man bliver på netop den her telefon.
    """
    admin_id = admin.id
    asyncio.run(validate_new_password(body.password))
    # Hentes EFTER opslaget på nettet, og låst: slettes hendes logins, må et login med
    # den gamle kode ikke kunne snige sig ind imellem.
    admin = _stadig_admin(request, db, admin_id, user_id)
    # Den, der driver appen, må for alle: ellers var en familie, hvor den eneste har glemt sin, lukket ude.
    ejer = _er_ejer(db, admin)
    # Begge familier må nulstille en fælles hjælper (William, 31. december 2026).
    vores = or_(User.household_id == admin.household_id, User.id.in_(select(Medlem.user_id).where(Medlem.household_id == admin.household_id)))
    bruger = db.scalar(select(User).where(User.id == user_id, *(() if ejer else (vores,))))
    if bruger is None:
        raise HTTPException(404, "Brugeren findes ikke.")
    if not ejer and _er_ejer(db, bruger):
        raise HTTPException(403, "Det kan kun den, der driver appen.")
    if bruger.source != "local":
        raise HTTPException(400, "Den bruger logger ind på en anden måde og har ingen adgangskode her.")
    # Uden den gamle kunne den, der låner en åben telefon, skifte koden og derefter give sig selv en nøgle.
    if bruger.id == admin.id and db.scalar(select(Telefonlogin.id).where(Telefonlogin.user_id == admin.id).limit(1)):
        _koden_igen(request, bruger, body.nuvaerende)
    bruger.password_hash = hash_password(body.password)
    bruger.midlertidig_til = None if bruger.id == admin.id else (
        now().replace(tzinfo=None) + dt.timedelta(days=MIDLERTIDIG_DAGE))
    db.execute(delete(BeskedModtager).where(BeskedModtager.user_id == bruger.id))
    db.execute(delete(Invitation).where(Invitation.fra_user_id == bruger.id))      # en, der var inde, kan have lavet et
    if bruger.id != admin.id:
        # Telefonen er væk, eller en fremmed har slået sin egen til. Admins egen nulstiller kun en anden:
        # ellers kunne den, der låner en åben telefon, både skifte koden og slippe for telefonens login.
        db.execute(delete(Telefonlogin).where(Telefonlogin.user_id == bruger.id))
        telefonlogin.glem(bruger.id)
        _saet_andre_paa_vent(db, bruger, admin.household_id)
    revoke_alle(db, bruger, gem=bruger.id != admin.id)      # gemmer det hele på én gang
    if bruger.id == admin.id:
        _saet_cookie(response, issue_session(db, bruger, request.headers.get("user-agent")), SESSION_DAYS * 86400)
    return {"ok": True, "name": bruger.name, "midlertidig_dage": None if bruger.id == admin.id else MIDLERTIDIG_DAGE}


class RettighederIn(BaseModel):
    role: str       # en af GYLDIGE_ROLLER, eller »ingen«: kontoen er lukket


@app.post("/api/auth/users/{user_id}/rettigheder")
def saet_rettigheder(
    user_id: int,
    body: RettighederIn,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Giv eller fjern en brugers rettigheder. Det gælder fra det næste, hun trykker på,
    for rollen læses ved hver forespørgsel.

    Aldrig sine egne. Så er der altid mindst én administrator tilbage: den, der spørger.
    Fjerner to administratorer hinanden på én gang, når kun den ene det (_stadig_admin).

    »ingen« sletter intet: hendes svar og billeder bliver stående med hendes navn, og
    adgangen kan gives igen.
    """
    if body.role not in GYLDIGE_ROLLER | {"ingen", "ejer"}:
        raise HTTPException(400, "ukendt rettighed")
    if user_id == admin.id:
        raise HTTPException(400, "Du kan ikke ændre dine egne rettigheder. Bed en anden administrator om det.")
    admin = _stadig_admin(request, db, admin.id, user_id)
    bruger = db.scalar(select(User).where(User.id == user_id, User.household_id == admin.household_id))
    if bruger is None:
        raise HTTPException(404, "Brugeren findes ikke.")
    # En administrator bestemmer i familien, ikke over den, der driver appen for alle.
    if (body.role == "ejer" or _er_ejer(db, bruger)) and not _er_ejer(db, admin):
        raise HTTPException(403, "Det kan kun den, der driver appen.")
    andre = db.scalars(select(Medlem).where(Medlem.user_id == bruger.id).order_by(Medlem.id)).all()
    if andre and body.role in ("curator", "admin", "ejer"):
        raise HTTPException(409, "Den konto hjælper også en anden familie og kan derfor ikke svare for jeres.")
    if andre and body.role == "ingen":
        # Hun er færdig hos os, men ikke hos dem: kontoen flytter med. Logget ud alligevel, så
        # telefonen ikke beholder vores barn.
        _flyt_hjem(db, bruger, andre)
        revoke_alle(db, bruger, gem=False)
        db.commit()
        return {"ok": True, "role": bruger.role, "active": False}
    if body.role == "ingen":
        bruger.active = False
        revoke_alle(db, bruger, gem=False)
    else:
        bruger.active, bruger.role = True, "admin" if body.role == "ejer" else body.role
        bruger.ejer = body.role == "ejer"
    if body.role in ("ingen", "contributor"):
        # Beskederne er familiens. Får hun rettigheden igen, slår hun dem selv til.
        db.execute(delete(BeskedModtager).where(BeskedModtager.user_id == bruger.id))
    db.commit()
    return {"ok": True, "role": bruger.role, "active": bruger.active}


@app.post("/api/auth/vaelg-adgangskode")
def vaelg_adgangskode(
    body: AdgangskodeIn,
    request: Request,
    response: Response,
    user: User | None = Depends(logget_ind_som),
    db: Session = Depends(get_session, scope="function"),
):
    """Brugeren vælger sin egen i stedet for den midlertidige. Kun dér: hun er lige
    logget ind med den, så den skal ikke skrives igen."""
    if user is None:
        raise HTTPException(401, "Log ind med den midlertidige adgangskode først.")
    if user.midlertidig_til is None:
        raise HTTPException(400, "Du har allerede din egen adgangskode.")
    if verify_password(user.password_hash or INGEN_BRUGER, body.password):
        raise HTTPException(400, "Det er den midlertidige. Vælg en anden, som kun du kender.")
    midlertidig = user.password_hash
    asyncio.run(validate_new_password(body.password))
    db.refresh(user, with_for_update=True)
    # Har admin lavet en ny imens, er det den, der gælder. Og er kontoen lukket imens, må
    # der ikke blive lavet et login, der virker igen den dag, den bliver åbnet.
    if not user.active or user.password_hash != midlertidig or user.midlertidig_til < now().replace(tzinfo=None):
        db.rollback()
        raise HTTPException(409, "Den midlertidige adgangskode gælder ikke mere. Bed om en ny.")
    user.password_hash, user.midlertidig_til = hash_password(body.password), None
    revoke_alle(db, user, gem=False)    # issue_session() gemmer det hele på én gang
    _saet_cookie(response, issue_session(db, user, request.headers.get("user-agent")), SESSION_DAYS * 86400)
    return {"ok": True}


@app.get("/api/auth/users")
def list_users(
    admin: User = Depends(require_admin),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Listen, der gør en invitation til en beslutning man kan se: hvem er
    allerede inviteret, med hvilken rolle, og har hun overhovedet logget
    ind. Kun det en admin skal bruge for at oprette en ny uden at lave en
    dublet — ALDRIG `password_hash`, `source` eller `household_id`.
    """
    hh = _hus(db, admin)
    med_telefon = set(db.scalars(select(Telefonlogin.user_id)))
    return [
        {
            "id": u.id,
            "email": u.email,
            "name": u.name,
            "role": u.role,
            "ejer": _er_ejer(db, u),
            "telefonlogin": u.id in med_telefon,
            "mangler_telefonlogin": mangler_telefonlogin(db, u),
            "active": u.active,
            # Samme UTC-uden-zone-fælde som taget_at ovenfor — se den note.
            # timespec="seconds", samme som taget_at i _foto_svar() —
            # ellers får den her mikrosekunder, som ingen har brug for.
            "last_login": (u.last_login.isoformat(timespec="seconds") + "Z")
            if u.last_login else None,
        }
        for u in db.scalars(
            select(User).where(User.household_id == hh.id).order_by(User.id)
        )
    ]


# --------------------------------------------------------------------------
# Flere familier (0.66.0)
# --------------------------------------------------------------------------

# Lukket, til den, der driver appen, har åbnet for det. En ny familie er folk udefra på den
# samme server, så det er et valg, ikke noget, en opdatering slår til.
FLERE_FAMILIER = os.getenv("FLERE_FAMILIER", "0") == "1"
INVITATION_DAGE = 7


def _aabent() -> None:
    if not FLERE_FAMILIER:
        raise HTTPException(403, "Der er ikke åbnet for flere familier endnu.")


def _familienavn(navn: str) -> str:
    navn = _rent_navn(navn)
    if not navn:
        raise HTTPException(400, "Skriv, hvad familien skal hedde.")
    return navn


def _ny_invitation(db: Session, hh_id: int, role: str, navn: str, fra: User) -> str:
    """Nøglen vises én gang, til den, der inviterer. Kalderen gemmer."""
    raa = secrets.token_urlsafe(32)
    db.add(Invitation(household_id=hh_id, noegle=hashlib.sha256(raa.encode()).hexdigest(), role=role, navn=navn[:120], fra_user_id=fra.id,
                      udloeber=now().replace(tzinfo=None) + dt.timedelta(days=INVITATION_DAGE)))
    return raa


@app.get("/api/familier")
def familier(_: User = Depends(require_ejer), db: Session = Depends(get_session, scope="function")):
    """Hvilke familier er her? Kun navn og antal konti: deres børn og svar er deres egne, også for den, der driver appen."""
    antal = dict(db.execute(select(User.household_id, func.count()).group_by(User.household_id)).all())
    foerste = default_household(db).id
    return {"aabent": FLERE_FAMILIER, "familier": [{"id": h.id, "navn": h.name, "konti": antal.get(h.id, 0), "din": h.id == foerste,
                                                    "siden": h.created_at.isoformat(timespec="seconds") + "Z"}
                                                   for h in db.scalars(select(Household).order_by(Household.id))]}


class FamilieIn(BaseModel):
    navn: str = Field(min_length=1, max_length=60)
    foraelder: str = Field(min_length=1, max_length=120)


@app.post("/api/familier")
def ny_familie(body: FamilieIn, ejer: User = Depends(require_ejer), db: Session = Depends(get_session, scope="function")):
    """
    En ny familie og en invitation til dens første administrator. Ingen konto, før hun selv laver den, og
    ingen allergener er slået til: hvad barnet ikke tåler, er det kun dem, der ved.
    """
    _aabent()
    navn, foraelder = _familienavn(body.navn), _rent_navn(body.foraelder)
    if not foraelder:
        raise HTTPException(400, "Skriv navnet på den første forælder.")
    hh = Household(name=navn, token=secrets.token_urlsafe(24))
    db.add(hh)
    db.flush()
    prof = Profile(household_id=hh.id, name="")
    db.add(prof)
    db.flush()
    for a in db.scalars(select(Allergen)):
        db.add(ProfileAllergen(profile_id=prof.id, allergen_id=a.id, severity="strict", active=False))
    noegle = _ny_invitation(db, hh.id, "admin", foraelder, ejer)
    db.commit()
    return {"ok": True, "id": hh.id, "noegle": noegle, "dage": INVITATION_DAGE}


@app.post("/api/familier/{hh_id}/invitation")
def ny_foerste_invitation(hh_id: int, ejer: User = Depends(require_ejer), db: Session = Depends(get_session, scope="function")):
    """Løb den første ud, eller blev den væk? Kun til en familie, ingen er kommet ind i endnu."""
    _aabent()
    hh = _tom_familie(db, hh_id)
    navn = db.scalar(select(Invitation.navn).where(Invitation.household_id == hh.id).order_by(Invitation.id.desc()).limit(1)) or ""
    db.execute(delete(Invitation).where(Invitation.household_id == hh.id))
    noegle = _ny_invitation(db, hh.id, "admin", navn, ejer)
    db.commit()
    return {"ok": True, "noegle": noegle, "dage": INVITATION_DAGE, "navn": navn}


def _tom_familie(db: Session, hh_id: int) -> Household:
    hh = db.get(Household, hh_id, with_for_update=True) if 0 < hh_id < 2**31 else None
    if hh is None or hh.id == default_household(db).id or db.scalar(select(User.id).where(User.household_id == hh.id).limit(1)):
        raise HTTPException(409, "Det kan kun gøres, før nogen er kommet ind i familien. Bagefter er den deres egen.")
    return hh


@app.delete("/api/familier/{hh_id}")
def slet_tom_familie(hh_id: int, _: User = Depends(require_ejer), db: Session = Depends(get_session, scope="function")):
    _slet_husstand(db, _tom_familie(db, hh_id))
    db.commit()
    return {"ok": True}


class FamilienavnIn(BaseModel):
    navn: str = Field(min_length=1, max_length=60)


@app.put("/api/familie")
def omdoeb_familie(body: FamilienavnIn, admin: User = Depends(require_admin), db: Session = Depends(get_session, scope="function")):
    """Det navn, en fælles hjælper ser ved siden af barnet."""
    _hus(db, admin).name = _familienavn(body.navn)
    db.commit()
    return {"ok": True}


@app.get("/api/familie")
def min_familie(admin: User = Depends(require_admin), db: Session = Depends(get_session, scope="function")):
    """Hjælpere fra andre familier og åbne invitationer. Ikke, hvilken familie de ellers hjælper."""
    hh = _hus(db, admin)
    med_telefon = set(db.scalars(select(Telefonlogin.user_id)))
    return {"navn": hh.name, "flere": FLERE_FAMILIER, "kan_slettes": hh.id != default_household(db).id,
            "hjaelpere": [{"id": u.id, "name": u.name, "email": u.email, "afventer": a is True, "telefonlogin": u.id in med_telefon}
                          for u, a in db.execute(select(User, Medlem.afventer).join(Medlem, Medlem.user_id == User.id)
                                                 .where(Medlem.household_id == hh.id).order_by(User.id))],
            "invitationer": [{"id": i.id, "navn": i.navn, "role": i.role, "udloeber": i.udloeber.isoformat(timespec="seconds") + "Z"} for i in db.scalars(
                select(Invitation).where(Invitation.household_id == hh.id, Invitation.udloeber > now().replace(tzinfo=None)).order_by(Invitation.id))]}


class InviterIn(BaseModel):
    navn: str = Field(min_length=1, max_length=120)
    role: str


@app.post("/api/familie/invitationer")
def inviter(body: InviterIn, admin: User = Depends(require_admin), db: Session = Depends(get_session, scope="function")):
    """Et link til én person. Det gælder, til det er brugt, trukket tilbage eller for gammelt."""
    navn = _rent_navn(body.navn)
    if not navn:
        raise HTTPException(400, "Skriv, hvem invitationen er til.")
    if body.role not in GYLDIGE_ROLLER:
        raise HTTPException(400, "ukendt rettighed")
    # Kun sine egne: navnet på en ny families første forælder skal kunne bruges til et nyt link.
    db.execute(delete(Invitation).where(Invitation.household_id == admin.household_id, Invitation.udloeber <= now().replace(tzinfo=None)))
    if (db.scalar(select(func.count()).select_from(Invitation).where(Invitation.household_id == admin.household_id)) or 0) >= 20:
        raise HTTPException(400, "Der er for mange åbne invitationer. Træk nogen af dem tilbage først.")
    noegle = _ny_invitation(db, admin.household_id, body.role, navn, admin)
    db.commit()
    return {"ok": True, "noegle": noegle, "dage": INVITATION_DAGE}


@app.delete("/api/familie/invitationer/{id_}")
def fortryd_invitation(id_: int, admin: User = Depends(require_admin), db: Session = Depends(get_session, scope="function")):
    if 0 < id_ < 2**31:
        db.execute(delete(Invitation).where(Invitation.id == id_, Invitation.household_id == admin.household_id))
        db.commit()
    return {"ok": True}


@app.delete("/api/familie/hjaelpere/{user_id}")
def fjern_hjaelper(user_id: int, admin: User = Depends(require_admin), db: Session = Depends(get_session, scope="function")):
    """Hun hjælper ikke os mere. Hendes konto er hendes og den anden families. Hun logges ud, så vores barn er væk fra telefonen."""
    u = db.get(User, user_id, with_for_update=True) if 0 < user_id < 2**31 else None
    if u is None or not db.execute(delete(Medlem).where(Medlem.user_id == user_id, Medlem.household_id == admin.household_id)).rowcount:
        raise HTTPException(404, "Det er ikke en hjælper hos jer.")
    revoke_alle(db, u)
    return {"ok": True}


@app.delete("/api/mine-familier/{hh_id}")
def meld_ud(hh_id: int, request: Request, response: Response, bruger: User = Depends(require_user), db: Session = Depends(get_session, scope="function")):
    """En hjælper stopper selv hos en familie, hun også hjælper. Den, hendes konto hører til, kan kun lukke den."""
    user_id = bruger.id
    db.expire_all()
    db.get(User, user_id, with_for_update=True)
    # Som i ja_til_invitation(): er det her login lukket imens, må det ikke lave et nyt.
    u = current_user(request, db)
    if u is None or u.id != user_id:
        raise HTTPException(401, "Du er blevet logget ud.")
    if not 0 < hh_id < 2**31 or not db.execute(delete(Medlem).where(Medlem.user_id == u.id, Medlem.household_id == hh_id)).rowcount:
        raise HTTPException(404, "Du hjælper ikke den familie. Er det den, der lavede din konto, så bed dem om at lukke den.")
    r = db.get(PersonValg, u.id)
    if r is not None:
        # Var kun deres barn valgt, må der ikke stå et tomt valg tilbage: så er alle valgt igen.
        db.delete(r)
    # Barnet skal også væk fra hendes andre telefoner. Den her får et nyt login i stedet.
    lokal = u.source == "local"
    revoke_alle(db, u, gem=False)
    if lokal:
        _saet_cookie(response, issue_session(db, u, request.headers.get("user-agent")), SESSION_DAYS * 86400)
    else:
        db.commit()
    return {"ok": True}


@app.post("/api/familie/hjaelpere/{user_id}/ja")
def hjaelper_er_den_samme(user_id: int, admin: User = Depends(require_admin), db: Session = Depends(get_session, scope="function")):
    """»Ja, det er aftalt«: hun har selv fået det nye login, og hun må se vores barn igen."""
    # Låst: nulstiller den anden familie igen i samme øjeblik, er det her ja ikke til DET.
    u = db.get(User, user_id, with_for_update=True, populate_existing=True) if 0 < user_id < 2**31 else None
    x = db.scalar(select(Medlem).where(Medlem.user_id == user_id, Medlem.household_id == admin.household_id)) if u is not None else None
    if x is None:
        raise HTTPException(404, "Det er ikke en hjælper hos jer.")
    # Til da kender den, der nulstillede, koden og kunne selv logge ind med den.
    if u.midlertidig_til is not None:
        raise HTTPException(409, f"Vent, til {u.name} har logget ind og valgt sin egen adgangskode. Den midlertidige kender den anden familie også.")
    x.afventer = False
    db.commit()
    return {"ok": True}


class NoegleIn(BaseModel):
    noegle: str = Field(min_length=20, max_length=100)


def _link_spand(request: Request) -> str:
    """Sin egen tæller: et gammelt link, der åbnes et par gange, må ikke spærre hele hjemmets login."""
    return afsender(request) + "#link"


def _find_invitation(db: Session, request: Request, noegle: str) -> Invitation:
    """Et gæt siger det samme som en brugt eller udløbet, og efter nogle stykker er der lukket."""
    spand = _link_spand(request)
    if tilbage := spaerret(spand):
        raise HTTPException(429, f"For mange forsøg. Prøv igen om {tilbage // 60 + 1} minutter.")
    aftryk = hashlib.sha256(noegle.encode()).hexdigest()
    # Familien låses først, som når den slettes: ellers kunne de to vente på hinanden.
    db.execute(select(Household.id).where(Household.id.in_(select(Invitation.household_id).where(Invitation.noegle == aftryk)))
               .with_for_update(read=True, key_share=True)).all()
    inv = db.scalar(select(Invitation).where(Invitation.noegle == aftryk, Invitation.udloeber > now().replace(tzinfo=None)).with_for_update())
    # Den, der lavede linket, skal stadig måtte: ellers kunne en, der er sat ned eller lukket ude, komme ind igen.
    fra = db.get(User, inv.fra_user_id or 0, populate_existing=True) if inv is not None else None
    if fra is None or not fra.active or fra.role != "admin" or not (fra.household_id == inv.household_id or _er_ejer(db, fra)):
        forsoeg_fejlede(spand)
        raise HTTPException(404, "Linket virker ikke mere. Bed om et nyt.")
    if inv.household_id != default_household(db).id:
        _aabent()
    return inv


@app.post("/api/invitation/se")
def se_invitation(body: NoegleIn, request: Request, bruger: User | None = Depends(current_user), db: Session = Depends(get_session, scope="function")):
    """Hvad siger hun ja til? POST, så nøglen aldrig står i en adresse eller en log."""
    inv = _find_invitation(db, request, body.noegle)
    hos = bruger is not None and inv.household_id in _familier(db, bruger)
    return {"familie": db.get(Household, inv.household_id).name, "role": inv.role, "navn": inv.navn, "allerede": hos,
            # Kun en hjælper kan høre til to steder, og kun som hjælper.
            "kan_sige_ja": bruger is not None and not hos and bruger.role == "contributor" and inv.role == "contributor" and FLERE_FAMILIER,
            "skal_vaelge_kode": bruger is not None and bruger.source == "local"}


class NyKontoIn(NoegleIn):
    email: str = Field(min_length=3, max_length=200)
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(max_length=200)


@app.post("/api/invitation/ny-konto")
def ny_konto(body: NyKontoIn, request: Request, response: Response, db: Session = Depends(get_session, scope="function")):
    """Lav sin egen konto med et link. Den eneste vej ind uden en administrator, og linket ER hans ja."""
    _find_invitation(db, request, body.noegle)
    email, navn = body.email.strip().lower(), _rent_navn(body.name)
    if "@" not in email[1:-1] or any(not c.isprintable() or c.isspace() for c in email):
        raise HTTPException(400, "Det ligner ikke en mail.")
    if not navn:
        raise HTTPException(400, "Skriv dit navn.")
    db.rollback()           # hold ikke låsen, mens der slås op på nettet
    asyncio.run(validate_new_password(body.password))
    kode = hash_password(body.password)
    inv = _find_invitation(db, request, body.noegle)        # forfra og låst: kan være brugt eller trukket tilbage imens
    if db.scalar(select(User.id).where(User.email == email)):
        forsoeg_fejlede(_link_spand(request))       # ellers kunne ét link bruges til at prøve mails af i det uendelige
        raise HTTPException(409, "Den mail har allerede en konto. Log ind, og åbn linket igen.")
    # Aldrig ejer: det giver kun en, der selv er det.
    user = User(household_id=inv.household_id, email=email, name=navn, password_hash=kode, role=inv.role, source="local", ejer=False)
    db.add(user)
    db.delete(inv)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Den mail har allerede en konto. Log ind, og åbn linket igen.") from None
    revoke_session(db, request.cookies.get(COOKIE))
    _saet_cookie(response, issue_session(db, user, request.headers.get("user-agent")), SESSION_DAYS * 86400)
    return {"ok": True}


class JaIn(NoegleIn):
    password: str | None = Field(default=None, max_length=200)
    nuvaerende: str | None = Field(default=None, max_length=200)


@app.post("/api/invitation/ja")
def ja_til_invitation(body: JaIn, request: Request, response: Response, user: User = Depends(require_user),
                      db: Session = Depends(get_session, scope="function")):
    """
    En hjælper med en konto siger ja til en familie mere. Kender nogen i den første familie hendes
    adgangskode, fordi de lavede kontoen for hende, kunne de logge ind som hende og se det andet barn.
    Det kan appen ikke vide, så hun vælger altid en ny.
    """
    _aabent()
    _find_invitation(db, request, body.noegle)
    user_id, ny = user.id, None
    if user.source == "local":
        if not body.password:
            raise HTTPException(428, "Vælg en ny adgangskode først, så kun du kender den.")
        # Ellers kunne den, der låner hendes åbne telefon, tage kontoen med et link.
        _koden_igen(request, user, body.nuvaerende)
        if verify_password(user.password_hash or "", body.password):
            raise HTTPException(400, "Vælg en anden adgangskode end den, du har nu.")
        db.rollback()
        asyncio.run(validate_new_password(body.password))
        ny = hash_password(body.password)
    # Forfra og låst: opslaget på nettet kan have taget sekunder.
    db.expire_all()
    inv = _find_invitation(db, request, body.noegle)
    db.get(User, user_id, with_for_update=True)
    # Som _stadig_admin(): blev adgangskoden nulstillet imens, er det her login lukket, og det må ikke lave et nyt.
    user = current_user(request, db)
    if user is None or user.id != user_id:
        raise HTTPException(401, "Du er blevet logget ud.")
    if inv.household_id in _familier(db, user):
        raise HTTPException(409, "Du er allerede med i den familie.")
    if user.role != "contributor" or inv.role != "contributor":
        raise HTTPException(409, "En konto kan kun svare for én familie. Lav en ny konto med en anden mail.")
    if gammel := db.scalar(select(Medlem).where(Medlem.user_id == user.id, Medlem.household_id == inv.household_id)):
        gammel.afventer = False         # et nyt link fra dem er også et ja
    else:
        db.add(Medlem(user_id=user.id, household_id=inv.household_id, created_at=now().replace(tzinfo=None)))
    db.delete(inv)
    if ny is not None:
        # Den, der lavede kontoen, kan også have slået SIN telefon til på den. Så dem forfra.
        db.execute(delete(Telefonlogin).where(Telefonlogin.user_id == user.id))
        telefonlogin.glem(user.id)
        user.password_hash, user.midlertidig_til = ny, None
        revoke_alle(db, user, gem=False)        # issue_session() gemmer det hele på én gang
    else:
        db.commit()
    if ny is not None:
        _saet_cookie(response, issue_session(db, user, request.headers.get("user-agent")), SESSION_DAYS * 86400)
    return {"ok": True}


class SletFamilieIn(BaseModel):
    navn: str = Field(max_length=60)


@app.delete("/api/familie")
def slet_familie(body: SletFamilieIn, admin: User = Depends(require_admin), db: Session = Depends(get_session, scope="function")):
    """
    Slet alt, der er familiens eget: børn, allergier, svar, historik og konti. Uigenkaldeligt. Billederne
    af pakkerne er fælles og bliver, uden navn. En hjælper, der også hjælper andre, beholder sin konto dér.
    """
    hh = db.get(Household, admin.household_id, with_for_update=True)
    if hh is None:
        raise HTTPException(401, "Familien er allerede slettet.")
    if hh.id == default_household(db).id:
        raise HTTPException(400, "Den første familie kan ikke slettes herfra: den driver appen.")
    if _rent_navn(body.navn).casefold() != hh.name.casefold():
        raise HTTPException(400, "Skriv familiens navn for at slette den.")
    foerste = default_household(db).id
    db.execute(update(ProductPhoto).where(ProductPhoto.household_id == hh.id).values(household_id=foerste, taget_af="", taget_af_user_id=None))
    konti = db.scalars(select(User).where(User.household_id == hh.id).order_by(User.id).with_for_update()).all()
    for u in konti:
        andre = db.scalars(select(Medlem).where(Medlem.user_id == u.id, Medlem.household_id != hh.id).order_by(Medlem.id)).all()
        revoke_alle(db, u, gem=False)
        if andre and u.role == "contributor":
            _flyt_hjem(db, u, andre)
            continue
        db.execute(update(ProductPhoto).where(ProductPhoto.taget_af_user_id == u.id).values(taget_af=None, taget_af_user_id=None))
        for t, felt in ((BeskedModtager, "user_id"), (Telefonlogin, "user_id"), (PersonValg, "user_id"), (Medlem, "user_id"), (Gentjek, "fra_user_id"), (Varsel, "fra_user_id")):
            db.execute(delete(t).where(getattr(t, felt) == u.id))
        db.delete(u)
    for u in db.scalars(select(User).join(Medlem, Medlem.user_id == User.id).where(Medlem.household_id == hh.id)).all():
        revoke_alle(db, u, gem=False)       # så barnet også er væk fra hendes telefon
    _slet_husstand(db, hh)
    db.commit()
    return {"ok": True}


def _slet_husstand(db: Session, hh: Household) -> None:
    db.flush()
    profiler = select(Profile.id).where(Profile.household_id == hh.id)
    db.execute(delete(ProfileAllergen).where(ProfileAllergen.profile_id.in_(profiler)))
    for t in (Verdict, ReviewItem, Gentjek, Svarlog, Varsel, Person, Medlem, Invitation, MappeArk, Profile):
        db.execute(delete(t).where(t.household_id == hh.id))
    db.execute(delete(Household).where(Household.id == hh.id))


# --------------------------------------------------------------------------
# Fuldt ingrediensindeks — filtrering og synonymforslag
# --------------------------------------------------------------------------


@app.get("/api/ingredients/suggest")
def ingredient_suggest(q: str, db: Session = Depends(get_session, scope="function")):
    """
    Graver stavemåder ud af jeres eget korpus, når I skal skrive en ny
    synonymliste. Søg "jordbær" og se hvad danske deklarationer faktisk
    kalder det.
    """
    return ix.suggest(db, q)


# At dømme alle varer koster. Uden et loft kunne en fremmed få hele appen til at stå i kø.
_GAESTESOEG = threading.BoundedSemaphore(2)


@contextmanager
def _soegeplads(bruger: User | None):
    if bruger is not None:
        yield
    elif _GAESTESOEG.acquire(timeout=1):
        try:
            yield
        finally:
            _GAESTESOEG.release()
    else:
        raise HTTPException(503, "Der bliver søgt meget lige nu. Prøv igen om lidt.")


@app.get("/api/soeg")
def soeg(
    q: str = "",
    status: str = "alle",
    fri_for: str | None = None,
    uden: str | None = None,
    allergens: str | None = None,
    uden_navn: bool = False,
    gruppe_: str | None = Query(None, alias="gruppe"),
    butik: str | None = Query(None, max_length=40),
    limit: int = 60,
    spor: str | None = Query(None, max_length=2000),
    hvem: str | None = Query(None, max_length=200),
    bruger: User | None = Depends(current_user),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Flad, sorteret liste over de varer, I har scannet.

    (0.25.0 fjernede den gamle godkendt-liste fra regnearket, som før
    blev slået sammen med de scannede varer her — se
    _drop_imported_product_tabellen() i app/db.py. Det gamle regneark
    findes stadig hos jer; det er kun appens kopi, der er væk.)

    Sikkerheden er den samme som på scan-skærmen: domme kommer fra
    `_verdict_rows`, så en manuel godkendelse ikke tæller, når en
    nyere liste modsiger den. Søgningen kan aldrig GØRE noget grønt — kun vise frem.

    Filtre (alle valgfrie, kombineres):
      q         fritekst i navn og mærke (æ/ø/å-tolerant), også andre ord
                for det samme: »smør« finder margarine, se app/soegeord.py
      uden_navn kun varer uden navn: dem kan ingen søgning finde, så svaret
                tæller de sikre af dem i `sikre_uden_navn`
      status    alle | safe | unsafe | uafklaret
      fri_for   kommaseparerede allergen-slugs: skjuler varer, hvor
                allergenet ER fundet. Bemærk: det er IKKE det samme som
                bevist fri — ukendt er stadig ukendt, og hver vare
                beholder sin egen farve.
      uden      kommaseparerede ord (»palmeolie«): skjuler varer, hvor ordet
                står i navnet eller ingredienserne. Som fri_for skjuler det kun.
                `liste` på hver vare siger, om der er ingredienser at lede i.

      gruppe    kun én hylde (»Brød«), se app/grupper.py. `facetter.gruppe`
                tæller dem i hyldernes egen rækkefølge
      butik     kun varer, der kan købes dér (0.78.0), se app/butikker.py. Kun med
                login; en vare uden kendt butik er ikke med. Navnet kan også
                skrives i `q`: »kiks netto«

    Uden søgeord står varerne hylde for hylde. Med søgeord står det, der
    passer bedst, øverst.

    Varerne sorteres med det gode først og det forbudte sidst — man
    søger for at finde noget, man kan spise.
    """
    gyldige = {"alle", "safe", "unsafe", "caution", "unverified", "uafklaret"}
    if status not in gyldige:
        raise HTTPException(400, f"status skal være en af: {', '.join(sorted(gyldige))}")
    if allergens is not None:
        slugs = _i_orden(s for s in (t.strip() for t in allergens.split(",")) if s in RULES.allergens)
        if not slugs:
            raise HTTPException(400, "ingen gyldige allergener angivet")
    else:
        slugs = list(RULES.allergens)

    fri = [s for s in (t.strip() for t in (fri_for or "").split(",")) if s in RULES.allergens]
    ord_ = [o for o in (normalize(t)[:60] for t in (uden or "").replace("\x00", "")[:1000].split(",")) if len(o) > 1][:10]
    # `login`: tror telefonen, at den er logget ind, og er den det ikke mere, er farverne her ikke familiens.
    with _soegeplads(bruger):
        return {"login": bruger is not None, "nyt_saet": allergens is not None and _nyt_saet(db, bruger, slugs)} | _soeg(db, bruger, slugs, q=q, status=status, fri=fri, uden=ord_, uden_navn=uden_navn, gruppe_=gruppe_, butik=butik,
                 limit=max(1, min(limit, 200)), spor=spor, hvem=_hvem(hvem))


def _soeg(db: Session, bruger: User | None, slugs: list[str], *, q: str = "", status: str = "alle",
          fri: list[str] | tuple = (), uden: list[str] | tuple = (), uden_navn: bool = False, gruppe_: str | None = None, butik: str | None = None, limit: int = 200,
          spor=EGET, hvem: frozenset[int] = frozenset(), kun: dict | None = None) -> dict:
    # `kun`: én person fra _personer(), uanset hvem der tjekkes for lige nu. Se mappe().
    familier = [(kun["hh"], kun["slugs"], kun["spor"])] if kun else _pr_familie(db, bruger, slugs, spor, hvem)

    # Alle domme i ét opslag — ellers bliver det N+1 forespørgsler, og
    # listen bliver langsom, netop som den bliver værd at bruge.
    domme = _domme(db, [h for h, _, _ in familier])

    q = (q or "").strip()[:100]
    # Forsiden er det, man leder efter på hylden. Det nyeste vinder.
    egen = _hus(db, bruger).id      # jeres eget vinder over en anden families
    forsider = {
        f.product_ean: f.id
        for f in db.scalars(
            select(ProductPhoto)
            .where(ProductPhoto.slags == "front")
            .order_by(ProductPhoto.household_id == egen, ProductPhoto.taget_at, ProductPhoto.id))
    }

    # »Skjul også varer med jordbær«, når familien ikke tjekker for jordbær: så
    # er det slet ikke dømt endnu. Tæller KUN til at skjule, aldrig i dommen.
    ekstra = [s for s in fri if s not in slugs]
    hvor = _butikker(db) if bruger is not None else {}      # hvor familien handler, er ikke for alle
    viser = butikker.viser(butik) if butik else set()

    # Skrevne ord: både i teksten og i indekset, som også kender Open Food Facts' led.
    med_ordet = ix.varer_med(db, uden)

    def har_ordet(p: Product) -> bool:
        if not uden:
            return False
        tekst = normalize(f"{_visningsnavn(p) or ''} | {p.ingredients_text or ''}")
        return p.ean in med_ordet or any(o in tekst for o in uden)

    hylde = _hylde

    # »drikkevarer« er også en søgning: på hele hylden. Kun hele navnet: »mælk« er
    # en vare, og på den hylde står der også tofu.
    soegt_hylde = next((g for g in GRUPPER if _soegenoegle(g) == _soegenoegle(q)), None)

    def raekke(p: Product, traef: int = 2) -> dict:
        rows, verdicts, stale, _ = _samlet_dom(db, p, familier, {h: d.get(p.ean, {}) for h, d in domme.items()})
        andre = [r for h, _, v in familier for r in _verdict_rows(db, h, p, ekstra, domme[h].get(p.ean, {}), v)[0]] if ekstra else []
        foto = forsider.get(p.ean)
        return {
            "ean": p.ean,
            "navn": _visningsnavn(p) or "Uden navn",
            "gruppe": hylde(p),
            "maerke": p.brand,
            "butikker": hvor.get(p.ean, []),
            "billede": p.image_url,
            "mini_url": f"/api/products/{p.ean}/foto/front/{foto}?mini=1" if foto else None,
            "loes": _er_loes(p.ean),
            "liste": bool((p.ingredients_text or "").strip()),
            "status": aggregate(verdicts),
            "stale": bool(stale),
            "uenig": _er_uenige(rows),
            # Kun til mappen: på skærmen står det på selve varen, men det kan papir ikke.
            **({"anden_siger_nej": any(r.get("anden") == "contains" for r in rows)} if kun else {}),
            "gentjek": p.ean in bedt,
            "problemer": [f"spor af {r['name'].lower()}" if r["basis"] in _NAVNGIVNE_SPOR else r["name"]
                          for r in rows if r["state"] == "contains"],
            "spor": [r["name"] for r in rows if r["state"] == "trace_risk"],
            "_traef": traef,
            "_ord": har_ordet(p),
            "_fundet": {r["slug"] for r in [*rows, *andre] if r["state"] in ("contains", "trace_risk")},
        }

    if bruger is None and familier[0][0] != FLERTAL:
        db.info["andres"] = {}      # som i _slaa_op()
        _hent_deklarationer(db)
    else:
        _hent_andres(db)
    bedt = _gentjek_i(db, list(domme), bruger)
    kandidater: list[dict] = []
    sikre_uden_navn = 0
    for p in db.scalars(select(Product)):
        navnloes = not (_visningsnavn(p) or "").strip()
        if uden_navn and not navnloes:
            continue
        # Navnet først: at dømme koster, at sammenligne et navn gør ikke.
        ramt = _navnetraef(q, _visningsnavn(p) or "Uden navn", p.brand, butikker_=[x for b in hvor.get(p.ean, []) for x in butikker.viser(b)]) if q else 2
        if not ramt and soegt_hylde and hylde(p) == soegt_hylde:
            ramt = 1
        if not ramt:
            # Kun hvor alt er svaret »fri«, kan den være sikker. Resten springes
            # over, FØR der dømmes: ellers koster en tilfældig søgning det hele.
            er_fri = lambda h, s: (v := domme[h].get(p.ean, {}).get(s)) is not None and v.state == State.FREE.value  # noqa: E731
            if (navnloes and (familier[0][0] == FLERTAL or all(er_fri(h, s) for h, fam_slugs, _ in familier for s in fam_slugs))
                    and raekke(p)["status"] == "safe"):
                sikre_uden_navn += 1
            continue
        kandidater.append(raekke(p, ramt))

    def match_status(k: dict) -> bool:
        if status == "alle":
            return True
        if status == "uafklaret":
            return k["status"] in ("caution", "unverified")
        return k["status"] == status

    def match_fri(k: dict) -> bool:
        return not k["_ord"] and not (k["_fundet"] & set(fri))

    def match_gruppe(k: dict) -> bool:
        return not gruppe_ or k["gruppe"] == gruppe_

    def match_butik(k: dict) -> bool:
        return not butik or bruger is None or not viser.isdisjoint(k["butikker"])

    def filtrer(*undtag: str) -> list[dict]:
        proever = {"status": match_status, "fri_for": match_fri, "gruppe": match_gruppe, "butik": match_butik}
        aktive = [f for navn, f in proever.items() if navn not in undtag]
        return [k for k in kandidater if all(f(k) for f in aktive)]

    uden_status = filtrer("status")
    status_antal = {
        "alle": len(uden_status),
        "safe": sum(k["status"] == "safe" for k in uden_status),
        "unsafe": sum(k["status"] == "unsafe" for k in uden_status),
        "uafklaret": sum(k["status"] in ("caution", "unverified") for k in uden_status),
    }
    hylder = [k["gruppe"] for k in filtrer("gruppe")]
    raekkefoelge = [*GRUPPER, ANDET]
    i_butik = [set(k["butikker"]) for k in filtrer("butik")] if bruger is not None else []
    facetter = {
        "status": status_antal,
        "gruppe": [{"navn": g, "antal": hylder.count(g)} for g in raekkefoelge
                   # Den valgte er altid med, også tom: ellers kan den ikke slås fra.
                   if g in hylder or g == gruppe_],
        "butik": [{"navn": b, "antal": n} for b in butikker.BUTIKKER if (n := sum(not butikker.viser(b).isdisjoint(x) for x in i_butik)) or b == butik] if bruger is not None else [],
    }

    traef = filtrer()
    # Det gode først, det forbudte sidst — man søger for at finde noget,
    # man kan spise.
    rang = {"safe": 0, "unverified": 1, "caution": 1, "unsafe": 2}
    # Det, der selv hedder »smør«, står før det, der hedder noget andet.
    traef.sort(key=lambda k: (0 if q else raekkefoelge.index(k["gruppe"]),
                              rang.get(k["status"], 9), -k["_traef"], k["navn"].lower()))
    _slip_listen(db)
    for k in kandidater:
        del k["_fundet"], k["_traef"], k["_ord"]

    return {
        "antal": len(traef),
        "vist": min(len(traef), limit),
        "varer": traef[:limit],
        "facetter": facetter,
        "sikre_uden_navn": sikre_uden_navn,
    }


@app.get("/api/kopi")
def kopi(
    response: Response,
    user: User = Depends(require_user),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Det, telefonen skal kunne svare uden signal (0.48.0): hver kendt vare med præcis den
    farve, »Find vare« viser nu, og det, den er regnet ud fra. Telefonen skriver selv, hvornår
    den er hentet. Kun for dem, der er logget ind: den siger, hvad barnet ikke tåler.
    """
    response.headers["Cache-Control"] = "no-store"
    slugs, valg = _brugers_slugs(db, user), _spor_valg(db, user)
    return {
        "hvem": user.email,
        "slugs": slugs,
        **{n: v for n, v in personer(user, db).items() if n in ("afventer", "hos", "personer")},      # i samme svar: ellers kunne den siges at gælde en, der ikke er med
        "spor": {s: valg[s] for s in slugs if s in valg},
        "varer": [{n: v[n] for n in ("ean", "navn", "maerke", "gruppe", "loes", "status", "stale", "problemer", "spor", "gentjek", "butikker")}
                  for v in (_soeg(db, user, slugs, limit=10**6)["varer"] if slugs else [])],
    }


def _butikker(db: Session, eans: list[str] | None = None) -> dict[str, list[str]]:
    """{stregkode: butikker}: det, mennesker har sagt, og kædens eget navn på pakken. Det, et menneske har taget af, bliver af.
    Uden `eans` er det alle varer."""
    from .ocr_klient import raa_tekst

    sagt: dict[str, dict[str, bool]] = {}
    kun = lambda q, felt: q if eans is None else q.where(felt.in_(eans))  # noqa: E731
    for r in db.scalars(kun(select(ProductButik), ProductButik.product_ean)):
        sagt.setdefault(r.product_ean, {})[r.butik] = r.vaek
    mappe_, laest = _billedmappe(), {}
    for ean, fil in db.execute(kun(select(ProductPhoto.product_ean, ProductPhoto.fil), ProductPhoto.product_ean)):
        laest.setdefault(ean, []).append(raa_tekst(mappe_ / fil))
    maerker = dict(db.execute(kun(select(Product.ean, Product.brand), Product.ean)).all())
    return {e: butikker.i_orden(butikker.uden({b for b, vaek in sagt.get(e, {}).items() if not vaek} | butikker.paa_pakken(maerker.get(e), laest.get(e, [])),
                                              {b for b, vaek in sagt.get(e, {}).items() if vaek})) for e in (maerker if eans is None else eans)}


def _laes_forsider(db: Session, eans: list[str]) -> None:
    """Forsiden af en vare med et navn er aldrig læst, men dér står kædens logo. Bestilles, til næste gang; der ventes ikke."""
    from .ocr_klient import forsidetekst

    for fil in db.scalars(select(ProductPhoto.fil).where(ProductPhoto.product_ean.in_(eans), ProductPhoto.slags == "front")):
        if (sti := _billedmappe() / fil).exists():
            forsidetekst(sti)


def _saet_butik(db: Session, ean: str, butik: str, med: bool) -> None:
    if med and (i_kaeden := butikker.KAEDER.get(butik)):      # hele kæden: så gælder et tidligere nej til én af dens butikker ikke mere
        db.execute(delete(ProductButik).where(ProductButik.product_ean == ean, ProductButik.butik.in_(i_kaeden), ProductButik.vaek.is_(True)))
    r = db.scalar(select(ProductButik).where(ProductButik.product_ean == ean, ProductButik.butik == butik).with_for_update())
    if r is None:
        db.add(ProductButik(product_ean=ean, butik=butik, vaek=not med))
    else:
        r.vaek, r.at = not med, now().replace(tzinfo=None)


def _butik_svar(user: User) -> dict:
    b, staar = butikker.gaelder(user.butik_nu, user.butik_nu_til, user.butik, now().replace(tzinfo=None))
    return {"butikker": list(butikker.BUTIKKER), "fast": user.butik, "nu": b if staar else None,
            "nu_til": user.butik_nu_til.isoformat(timespec="seconds") + "Z" if staar else None}


class ButikValg(BaseModel):
    fast: str | None = Field(default=None, max_length=40)
    nu: str | None = Field(default=None, max_length=40)


@app.get("/api/butik")
def min_butik(user: User = Depends(require_user)):
    return _butik_svar(user)


@app.put("/api/butik")
def vaelg_butik(body: ButikValg, user: User = Depends(require_user), db: Session = Depends(get_session, scope="function")):
    """Kun det felt, der er sendt, ændres. null er »ingen«."""
    for felt in body.model_fields_set:
        if (v := getattr(body, felt)) is not None and v not in butikker.BUTIKKER:
            raise HTTPException(400, "Den butik kender appen ikke.")
    u = db.get(User, user.id)
    if "fast" in body.model_fields_set:
        u.butik = body.fast
    if "nu" in body.model_fields_set:
        u.butik_nu, u.butik_nu_til = body.nu, now().replace(tzinfo=None) + dt.timedelta(hours=butikker.NU_TIMER) if body.nu else None
    db.commit()
    return _butik_svar(u)


class ButikIn(BaseModel):
    butik: str = Field(max_length=40)
    med: bool = True


def _vare_til_butik(db: Session, ean: str) -> str:
    ean = "".join(ch for ch in ean if ch.isdigit())
    if _er_loes(ean) or db.get(Product, ean) is None:
        raise HTTPException(404, "varen findes ikke")
    return ean


@app.post("/api/products/{ean}/butik")
def saet_butik(ean: str, body: ButikIn, _: User = Depends(require_user), db: Session = Depends(get_session, scope="function")):
    ean = _vare_til_butik(db, ean)
    if body.butik not in butikker.BUTIKKER:
        raise HTTPException(400, "Den butik kender appen ikke.")
    _saet_butik(db, ean, body.butik, body.med)
    try:
        db.commit()
    except IntegrityError:      # to trykkede på én gang; den andens række er der nu
        db.rollback()
        _saet_butik(db, ean, body.butik, body.med)
        db.commit()
    return {"butikker": _butikker(db, [ean])[ean]}


@app.post("/api/products/{ean}/scannet")
def scannet(ean: str, user: User = Depends(require_user), db: Session = Depends(get_session, scope="function")):
    return _i_haanden(db, user, _vare_til_butik(db, ean))


def _i_haanden(db: Session, user: User, ean: str) -> dict:
    """
    Hun har lige scannet pakken, ikke bare åbnet varen fra en liste. Står hun i en butik, er varen dér. Den faste
    butik er kun et gæt: den sættes, når ingen butik er kendt. Har nogen taget butikken af, bliver den af. Gemmer selv.
    """
    kendt = _butikker(db, [ean])[ean]
    butik, staar = butikker.gaelder(user.butik_nu, user.butik_nu_til, user.butik, now().replace(tzinfo=None))
    sat = None
    if butik and butik not in kendt and (staar or not kendt):
        r = db.scalar(select(ProductButik).where(ProductButik.product_ean == ean, ProductButik.butik == butik))
        if r is None:
            db.add(ProductButik(product_ean=ean, butik=butik, vaek=False))
            try:
                db.commit()
                sat = butik
            except IntegrityError:
                db.rollback()
    return {"butikker": _butikker(db, [ean])[ean] if sat else kendt, "sat": sat}


def _mappe_ark(db: Session, p: dict) -> tuple[dict[str, dict[int, dict]], dict | None]:
    """Det, der sidder i personens mappe nu: {fane: {nr: indhold}} og forsiden."""
    ud: dict[str, dict[int, dict]] = {}
    for r in db.scalars(select(MappeArk).where(MappeArk.household_id == p["hh"], MappeArk.person_id == max(p["id"], 0))):
        ud.setdefault(r.fane, {})[r.nr] = {**r.indhold, "at": r.at.isoformat(timespec="seconds") + "Z"}
    return ud, (ud.pop("", {}) or {}).get(0)


@app.get("/api/mappe")
def mappe(
    response: Response,
    person: int = 0,
    user: User = Depends(require_user),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Det, ÉN person må få, til en mappe på papir (0.76.0): til den, der passer barnet og ikke har en telefon.

    Papir kan ikke rettes bagefter. Derfor er kun det med, der er grønt og uden den mindste tvivl:
    har nogen bedt om et gentjek, er nogen uenig, eller er opskriften ændret, er varen ikke med. Uden
    navn eller billede af forsiden kan ingen kende den på hylden, så den siges i stedet til forælderen.

    `ark` siger, hvad der står på hvert ark, og om det skal skiftes, se app/mappe.py (0.77.0).
    """
    response.headers["Cache-Control"] = "no-store"
    p = next((x for x in _personer(db, user) if x["id"] == person), None)
    if p is None:
        raise HTTPException(404, "Personen findes ikke.")
    if not p["slugs"]:          # uden en allergi er alt »grønt«
        raise HTTPException(400, "Vælg først, hvad personen ikke tåler.")
    # Et billede af ingredienserne, der er nyere end svaret, har ingen set på endnu, heller ikke når appen intet fandt på
    # det. Skærmen siger »billedet er nyere end svaret«. Det ældste af svarene tæller: hvert af dem skal være nyere.
    svaret = dict(db.execute(select(Verdict.product_ean, func.min(Verdict.decided_at)).join(Allergen, Allergen.id == Verdict.allergen_id).where(
        Verdict.household_id == p["hh"], Verdict.basis == Basis.MANUAL.value, Allergen.slug.in_(p["slugs"])).group_by(Verdict.product_ean)).all())
    nyeste = dict(db.execute(select(ProductPhoto.product_ean, func.max(ProductPhoto.taget_at)).where(
        ProductPhoto.slags == "deklaration").group_by(ProductPhoto.product_ean)).all())
    uset = {e for e, at in nyeste.items() if e in svaret and at > svaret[e] and not _er_loes(e)}
    varer, tvivl, mangler = [], [], []
    for v in _soeg(db, user, p["slugs"], limit=10**6, status="safe", kun=p)["varer"]:
        kort = {n: v[n] for n in ("ean", "navn", "maerke", "gruppe", "loes", "mini_url")} | {"butikker": butikker.paa_papir(v["butikker"])}
        if v["stale"] or v["uenig"] or v["gentjek"] or v["problemer"] or v["anden_siger_nej"] or v["ean"] in uset:
            tvivl.append(kort)
        elif v["navn"] == "Uden navn" or not (v["mini_url"] or v["loes"]):
            mangler.append(kort)
        else:
            varer.append(kort)
    _laes_forsider(db, [v["ean"] for v in varer if not v["butikker"] and not v["loes"]])
    allergener = [RULES.allergens[s]["meta"]["name_da"] for s in p["slugs"]]
    # Ellers læser hun »kan indeholde spor af mælk« på en vare, mappen siger er i orden, og ved ikke, hvad der gælder.
    spor_ok = [RULES.allergens[s]["meta"]["name_da"] for s in p["slugs"] if p["spor"].get(s) == "spor_ok"]
    skrevet, forside = _mappe_ark(db, p)
    ark = mappen.ark(varer, skrevet, [*GRUPPER, ANDET, mappen.LOESE])
    aftryk = hashlib.sha256(json.dumps([p["navn"], p["familie"], allergener, spor_ok, list(dict.fromkeys(a["fane"] for a in ark if not a["tomt"]))],
                                       ensure_ascii=False).encode()).hexdigest()[:16]
    return {"navn": p["navn"], "allergener": allergener, "spor_ok": spor_ok,
            "dato": now().replace(tzinfo=None).isoformat(timespec="seconds") + "Z", "varer": varer, "tvivl": tvivl, "mangler": mangler, "ark": ark,
            "forside": {"aftryk": aftryk, "ny": forside is None, "rettet": bool(forside and forside.get("aftryk") != aftryk)}}


@app.get("/api/mappe/ud")
def mappe_ud(response: Response, user: User = Depends(require_curator), db: Session = Depends(get_session, scope="function")):
    """Sider i en mappe på papir med en vare, der ikke er grøn mere. Hurtig, når der ingen mappe er."""
    response.headers["Cache-Control"] = "no-store"
    ud = []
    for p in _personer(db, user):
        if p["slugs"] and p["hh"] == user.household_id and _mappe_ark(db, p)[0]:
            ark = [{"fane": a["fane"], "nr": a["nr"], "vaek": a["vaek"]} for a in mappe(response, p["id"], user, db)["ark"] if a["vaek"]]
            if ark:
                ud.append({"navn": p["navn"], "ark": ark})
    return ud


class ArkIn(BaseModel):
    fane: str = Field(max_length=60)
    nr: int = Field(ge=0, le=10_000)
    eans: list[str] = Field(default_factory=list, max_length=mappen.PR_ARK_LOESE)
    aftryk: str = Field(pattern=r"^[0-9a-z]{0,16}$")


class SkrevetIn(BaseModel):
    person: int = 0
    ark: list[ArkIn] = Field(max_length=500)
    # Hele mappen er skrevet ud: så er der ikke andre ark i den.
    hele: bool = False
    # Der er trykket »Udskriv«, og mere ved vi ikke. Lægges til det, der stod, og fjerner aldrig noget.
    maaske: bool = False


@app.post("/api/mappe/skrevet")
def mappe_skrevet(body: SkrevetIn, user: User = Depends(require_user), db: Session = Depends(get_session, scope="function")):
    """De her ark sidder i mappen nu. Kun til at sige, hvad der skal skiftes næste gang."""
    p = next((x for x in _personer(db, user) if x["id"] == body.person), None)
    if p is None:
        raise HTTPException(404, "Personen findes ikke.")
    db.execute(select(Household.id).where(Household.id == p["hh"]).with_for_update()).all()      # ét ad gangen pr. familie
    navne = {x.ean: _visningsnavn(x) or "Uden navn" for x in db.scalars(select(Product).where(Product.ean.in_({e for a in body.ark for e in a.eans if e.isascii() and e.isdigit()})))}
    denne = (MappeArk.household_id == p["hh"], MappeArk.person_id == max(p["id"], 0))
    if any(a.fane not in {"", *GRUPPER, ANDET, mappen.LOESE} for a in body.ark):
        raise HTTPException(400, "Den side kender appen ikke.")
    findes = {(x.fane, x.nr): x.indhold for x in db.scalars(select(MappeArk).where(*denne))}
    # En hjælper kan lave sin egen mappe, men må ikke kunne slette forældrenes advarsler om den, de har lavet.
    laeg_til = body.maaske or user.role == "contributor"
    if body.hele and not laeg_til:
        db.execute(delete(MappeArk).where(*denne))
    for a in {(a.fane, a.nr): a for a in body.ark}.values():
        foer = findes.get((a.fane, a.nr), {})
        eans = [e for e in dict.fromkeys(a.eans) if e in navne]
        nyt = {"eans": eans, "navne": [navne[e] for e in eans], "aftryk": a.aftryk}
        if body.maaske:
            if not eans:
                continue
            nyt = {"eans": foer.get("eans", []), "navne": foer.get("navne", []), "aftryk": foer.get("aftryk", "")}
        if laeg_til and a.fane:
            gamle = {**(foer.get("maaske") or {}), **dict(zip(foer.get("eans", []), foer.get("navne", []))), **({e: navne[e] for e in eans} if body.maaske else {})}
            nyt["maaske"] = {e: n for e, n in gamle.items() if e not in nyt["eans"]}
        db.execute(delete(MappeArk).where(*denne, MappeArk.fane == a.fane, MappeArk.nr == a.nr))
        if eans or not a.fane or nyt.get("maaske"):          # et tomt ark er taget ud
            db.add(MappeArk(household_id=p["hh"], person_id=max(p["id"], 0), fane=a.fane, nr=a.nr, indhold=nyt))
    db.commit()
    return {"ok": True}


@app.get("/api/products")
def product_filter(
    exclude: str | None = None,
    include: str | None = None,
    limit: int = 100,
    db: Session = Depends(get_session, scope="function"),
):
    """Fritekstfiltrering på hele indekset. Kommasepareret."""
    limit = max(1, min(limit, 200))   # samme loft som /api/soeg
    split = lambda v: [t.strip() for t in (v or "").split(",") if t.strip()]  # noqa: E731
    rows = ix.filter_products(db, exclude=split(exclude), include=split(include), limit=limit)
    unindexed = sum(1 for r in rows if not r["indexed"])
    return {
        "count": len(rows),
        "unindexed": unindexed,
        "warning": (
            f"{unindexed} varer har ingen indekserede ingredienser og slipper "
            "derfor gennem ethvert fravalg. Filtrering er til at finde varer, "
            "ikke til at afgøre om de er sikre."
        )
        if unindexed
        else None,
        "products": rows,
    }


# --------------------------------------------------------------------------
# OCR
# --------------------------------------------------------------------------


SLAGS = {"front": "Forside", "deklaration": "Deklaration"}

# Deklarationen er dét, man skal kunne LÆSE igen — 6-punkts tryk på
# krøllet folie. Den gemmes derfor tæt på telefonens egen opløsning og
# uden farve-underprøvning (subsampling 0), som ellers smører netop de
# tynde bogstavstreger ud. Forsiden skal kun kunne genkendes.
# Et deklarationsfoto fylder ~2-4 MB; 583 varer bliver et par GB.
FOTO_MAX = {
    # Over 1600 har ingen virkning: telefonen skalerer selv, se krympForside().
    "front": int(os.getenv("FOTO_MAX_FRONT", "1600")),
    "deklaration": int(os.getenv("FOTO_MAX_DEKLARATION", "4096")),
}
FOTO_KVALITET = {"front": 82, "deklaration": 94}
# Miniaturen vises i listen. Uden den ville et tryk på en vare hente
# fuldbilledet over mobildata, midt i Netto.
MINI_MAX = 480


# Få kB kan pakke sig ud til en GB hukommelse. Telefoner tager op til 50 MP.
MAKS_PIXELS = 70_000_000
MIN_LEDIG = int(float(os.getenv("MIN_LEDIG_GB", "5")) * 1e9)


def _ikke_for_stort(img) -> None:
    if img.width * img.height > MAKS_PIXELS:
        raise HTTPException(413, "Billedet har for mange pixels. Tag et almindeligt billede.")


def _billedmappe() -> Path:
    from .db import DATA_DIR

    mappe = DATA_DIR / "billeder"
    mappe.mkdir(parents=True, exist_ok=True)
    return mappe


def _rens(ean: str, slags: str) -> tuple[str, str]:
    """Kun cifre og en kendt slags — filnavnet bygges af de to, så der er
    ingen vej fra en URL til en sti, brugeren selv har fundet på."""
    r = "".join(ch for ch in ean if ch.isdigit())
    if not 8 <= len(r) <= 14:
        raise HTTPException(400, "stregkoden ser ikke rigtig ud")
    if slags not in SLAGS:
        raise HTTPException(400, f"slags skal være en af: {', '.join(SLAGS)}")
    return r, slags


def _foto_familie(bruger: User | None, hh_id: int | None = None) -> bool:
    """`taget_af` er en VOKSENS navn og ryger ikke ud af huset — og siden
    0.20.0 dækker "indlogget" også en inviteret bidragyder. Familien, dem
    der rent faktisk bekræfter en vare og har brug for at vide hvis
    billede de kigger på, er curator/admin. En bidragyder har intet brug
    for at se sit eget navn ekko'et tilbage. Delt af _foto_svar() og
    _alle_fotos_svar(), så de to ikke kan komme til at gate forskelligt.
    `hh_id`: billedets familie. Navnet på en voksen i en anden familie er ikke vores."""
    return bruger is not None and bruger.role in ("curator", "admin") and hh_id in (None, bruger.household_id)


def _foto_kan_slette(f: ProductPhoto, bruger: User | None, ejer: bool) -> bool:
    """Samme regel som slet_foto() håndhæver — delt, så en knap i
    grænsefladen aldrig kan blive vist for noget, brugeren rent faktisk
    får 403 på. Curator/admin må slette sin egen
    families, og den, der driver appen, alle; en bidragyder kun sit eget
    (afgjort af `taget_af_user_id`, ikke af navnestrengen `taget_af`)."""
    if bruger is None:
        return False
    if bruger.role in ("curator", "admin") and (f.household_id == bruger.household_id or ejer):
        return True
    return f.taget_af_user_id == bruger.id


def _foto_svar(db: Session, ean: str, bruger: User | None = None) -> dict:
    """Ét indslag pr. slags — det NYESTE, hvis der ligger flere (siden
    0.21.0 erstatter et nyt foto ikke længere det gamle). ORDER BY
    (taget_at, id) ASC, så dict-tildelingen naturligt lader den seneste
    vinde — `id` er tiebreak ved samme sekund-præcise tidsstempel, ligesom
    hent_foto()s (taget_at DESC, id DESC), så de to ruter aldrig kan
    komme til at pege på to FORSKELLIGE billeder som "det nyeste". Se
    _alle_fotos_svar() for ALLE billeder, ikke kun det nyeste pr. slags."""
    ud, ejere = {}, {}
    egen = _hus(db, bruger).id
    for f in db.scalars(
        select(ProductPhoto)
        .where(ProductPhoto.product_ean == ean)
        .order_by(ProductPhoto.taget_at, ProductPhoto.id)
    ):
        v = int(f.taget_at.timestamp())
        # Forsiden er det, varen kendes på. En anden families nyere billede må ikke skifte den ud på jeres grønne vare.
        if f.slags == "front" and "front" in ud and f.household_id != egen and ejere["front"] == egen:
            ud["front"]["nr"] = max(f.id, ud["front"]["nr"])
            continue
        ejere[f.slags] = f.household_id
        nr = f"/{f.id}" if f.slags == "front" else ""
        ud[f.slags] = {
            "id": f.id,
            # Det højeste nummer, der er sendt, også hvis det billede er ældre. Kommer der et højere, mens nogen
            # svarer, er det ikke set. Se `foto` i ConfirmIn.
            "nr": max(f.id, ud.get(f.slags, {}).get("nr", 0)),
            "url": f"/api/products/{ean}/foto/{f.slags}{nr}?v={v}",
            "mini_url": f"/api/products/{ean}/foto/{f.slags}{nr}?v={v}&mini=1",
            # "Z" med vilje: taget_at er UTC (models.now()) men gemmes
            # naivt, og uden zone læser browseren isoformat() som LOKAL
            # tid — et foto taget kl. 23:30 stod som 21:30, og et taget
            # mellem midnat og kl. 02 viste GÅRSDAGENS dato.
            "taget_at": f.taget_at.isoformat(timespec="seconds") + "Z",
            **({"taget_af": f.taget_af} if _foto_familie(bruger, f.household_id) else {}),
            "bredde": f.bredde,
            "hoejde": f.hoejde,
        }
    return ud


def _alle_fotos_svar(db: Session, ean: str, bruger: User | None) -> dict:
    """
    ALLE billeder af varen, grupperet pr. slags, nyeste først — i
    modsætning til _foto_svar() (kun det NYESTE pr. slags), som det
    lille galleri på scan-kortet bruger uændret.

    Findes, fordi intet endepunkt før udleverede et `foto_id` for et
    ÆLDRE billede: en curator kunne ikke rydde op i dem ved gennemgang,
    og en bidragyder kunne ikke selv slette et billede, hun havde
    fortrudt. Hvert billede får sin egen URL via hent_bestemt_foto()
    (`.../foto/{slags}/{id}`), ikke den "nyeste vinder"-rute — ellers
    ville to billeder af samme slags vise det SAMME billede i galleriet.
    """
    ejer = _er_ejer(db, bruger)
    ud: dict[str, list[dict]] = {slags: [] for slags in SLAGS}
    for f in db.scalars(
        select(ProductPhoto)
        .where(ProductPhoto.product_ean == ean)
        .order_by(ProductPhoto.taget_at.desc(), ProductPhoto.id.desc())
    ):
        v = int(f.taget_at.timestamp())
        ud.setdefault(f.slags, []).append({
            "id": f.id,
            "slags": f.slags,
            "url": f"/api/products/{ean}/foto/{f.slags}/{f.id}?v={v}",
            "mini_url": f"/api/products/{ean}/foto/{f.slags}/{f.id}?v={v}&mini=1",
            "taget_at": f.taget_at.isoformat(timespec="seconds") + "Z",
            **({"taget_af": f.taget_af} if _foto_familie(bruger, f.household_id) else {}),
            "bredde": f.bredde,
            "hoejde": f.hoejde,
            # Beregnet server-side, ikke gættet i grænsefladen: samme
            # regel som slet_foto() selv håndhæver (_foto_kan_slette()),
            # så der aldrig kan vises en sletteknap, kaldet ville få 403
            # tilbage på.
            "kan_slette": _foto_kan_slette(f, bruger, ejer) and not _skal_blive(db, f),
        })
    return ud


def _foto_filnavne(ean: str, slags: str) -> tuple[str, str]:
    """Unikt filnavn til fuldbillede + miniature. Før 0.21.0 var det altid
    "{ean}_{slags}.jpg" — ét billede pr. slags erstattede det forrige, så
    navnet kunne være forudsigeligt. Nu ligger flere billeder side om
    side, og har brug for hvert sit navn; formatet ender stadig på
    ".jpg", så _mini_fil() virker uændret på gamle OG nye filer."""
    token = secrets.token_hex(6)
    fil = f"{ean}_{slags}_{token}.jpg"
    return fil, _mini_fil(fil)


def _mini_fil(fil: str) -> str:
    return fil[:-4] + "_mini.jpg" if fil.endswith(".jpg") else fil + "_mini"


def _slet_fotofiler(fil: str) -> None:
    """Alt, der hører til ét billede: fuldt, miniature og den gemte læsning."""
    from .ocr_klient import laest_fil

    mappe = _billedmappe()
    for sti in (mappe / fil, mappe / _mini_fil(fil), laest_fil(mappe / fil)):
        sti.unlink(missing_ok=True)


def _send_foto(f: ProductPhoto, mini: bool) -> FileResponse:
    mappe = _billedmappe()
    sti = mappe / f.fil
    if mini:
        lille = mappe / _mini_fil(f.fil)
        # Billeder gemt før miniaturerne fandtes har kun fuldudgaven.
        sti = lille if lille.exists() else sti
    if not sti.exists():
        raise HTTPException(404, "intet billede")
    return FileResponse(sti, media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})


def _gem_filer(image: UploadFile, ean: str, slags: str) -> tuple[str, str, tuple[int, int]]:
    """Pak billedet ud, og gem det i to størrelser. Kun inden i billedplads()."""
    from PIL import Image, ImageOps

    data = image.file.read()
    if len(data) > 30 * 1024 * 1024:
        raise HTTPException(413, "Billedet er for stort (max 30 MB).")
    try:
        img = Image.open(io.BytesIO(data), formats=BILLEDTYPER)
        _ikke_for_stort(img)
        if img.mode != "RGB":
            img = img.convert("RGB")
        # Mindre FØRST, så drejet: ellers lå det i fuld størrelse tre gange i hukommelsen.
        img.thumbnail((FOTO_MAX[slags],) * 2, Image.LANCZOS)
        img = ImageOps.exif_transpose(img)
        img.info.clear()        # ellers følger kommentaren i en JPEG med ud
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(400, "Billedet kunne ikke læses. Brug et almindeligt foto (JPG, PNG eller WebP).") from e

    fil, mini_fil = _foto_filnavne(ean, slags)
    mappe = _billedmappe()
    # Databasen ligger på den samme disk: løber den tør, går alt i stå.
    if shutil.disk_usage(mappe).free < MIN_LEDIG:
        raise HTTPException(507, "Der er ikke plads til flere billeder på serveren.")
    try:
        img.save(mappe / fil, "JPEG", quality=FOTO_KVALITET[slags],
                 subsampling=0 if slags == "deklaration" else 2)
        mini = img.copy()
        mini.thumbnail((MINI_MAX, MINI_MAX), Image.LANCZOS)
        mini.save(mappe / mini_fil, "JPEG", quality=78, optimize=True)
    except OSError:
        # Fuld disk: telefonen prøver igen hvert halve minut, og hvert forsøg efterlod et halvt billede.
        for f in (fil, mini_fil):
            (mappe / f).unlink(missing_ok=True)
        raise
    return fil, mini_fil, img.size


@app.post("/api/products/{ean}/foto")
def gem_foto(
    ean: str,
    slags: str = "deklaration",
    image: UploadFile = File(...),
    noegle: str | None = Query(None, pattern=r"^[A-Za-z0-9]{8,40}$"),
    # Sekunder siden billedet blev taget: det kan have ventet på telefonen.
    alder: int = Query(0, ge=0),
    # require_user, ikke require_curator: en inviteret bidragyder (contributor)
    # må sende billeder ind. `taget_af` bærer navnet videre, så familien
    # altid kan se og spørge, hvem der har fotograferet hvad.
    user: User = Depends(require_user),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Gem et billede af varen — forsiden eller deklarationen — så I kan
    læse etiketten igen derhjemme uden at have pakken.

    Billedet er jeres eget og bliver på serveren. Det er IKKE et bevis:
    et foto gør ingen vare grøn, og dommen kommer stadig fra motoren
    eller fra en bekræftelse mod emballagen. Uploaderen kan være en
    inviteret bidragyder, ikke kun familien selv.

    Hvert kald opretter et NYT billede (siden 0.21.0) — intet erstattes
    automatisk. Ingredienslisten kan være ændret siden sidste foto, og en
    bidragyder skal altid kunne lægge et nyt til, uden at overskrive en
    andens arbejde. Ingen udsmidning; en curator rydder selv op (se
    DELETE herunder).
    """
    ean, slags = _rens(ean, slags)
    if _er_loes(ean) and db.get(Product, ean) is None:
        raise HTTPException(404, "varen findes ikke")
    if noegle and (kendt := db.scalar(select(ProductPhoto.id).where(
            ProductPhoto.noegle == noegle, ProductPhoto.product_ean == ean, ProductPhoto.slags == slags,
            ProductPhoto.taget_af_user_id == user.id))) is not None:
        return {"ok": True, "slags": slags, "foto_id": kendt, "fotos": _foto_svar(db, ean, user)}
    db.close()          # der kan være kø; hold ikke forbindelsen imens
    try:
        with billedplads():
            fil, mini_fil, stoerrelse = _gem_filer(image, ean, slags)
    except TimeoutError:
        raise HTTPException(503, "Der bliver sendt mange billeder lige nu. Prøv igen om lidt.") from None
    mappe = _billedmappe()

    hh = _hus(db, user)
    # Begge JPEG'er ligger allerede på disken (ovenfor) FØR databasen har
    # sagt god for det. Fejler indsættelsen eller commit'et, skal filerne
    # ikke blive stående uopnåelige for altid — næste forsøg får et helt
    # nyt, tilfældigt filnavn (se _foto_filnavne()), så det gamle par ville
    # aldrig blive fundet eller ryddet op igen.
    ny_vare = False
    for sidste in (False, True):
        try:
            if db.get(Product, ean) is None:
                ny_vare = True
                # Ukendt stregkode er netop dér, et billede er mest værd — så
                # opret varen, som bekræftelsen også gør. `product_ean` er en
                # RIGTIG fremmednøgle (app/models.py) — uden rækken her ville
                # selve indsættelsen fejle på Postgres, og varen ville samtidig
                # forblive usynlig for /api/soeg, som lister ud fra Product.
                db.add(Product(ean=ean, source="manual"))
                db.flush()
            # Låst: to faner kan sende det samme ventende billede i samme øjeblik.
            db.get(Product, ean, with_for_update=True)
            if noegle and (kendt := db.scalar(select(ProductPhoto.id).where(
                    ProductPhoto.noegle == noegle, ProductPhoto.product_ean == ean, ProductPhoto.slags == slags,
                    ProductPhoto.taget_af_user_id == user.id))) is not None:
                db.rollback()
                (mappe / fil).unlink(missing_ok=True)
                (mappe / mini_fil).unlink(missing_ok=True)
                return {"ok": True, "slags": slags, "foto_id": kendt, "fotos": _foto_svar(db, ean, user)}
            f = ProductPhoto(household_id=hh.id, product_ean=ean, slags=slags)
            f.fil = fil
            f.bredde, f.hoejde = stoerrelse
            f.taget_af = user.name
            f.taget_af_user_id = user.id
            nu = now().replace(tzinfo=None)
            f.taget_at = nu - dt.timedelta(seconds=min(alder, 14 * 86400))
            # Er varen svaret, mens billedet ventede, har ingen set det. Så er det nyt for
            # familien, uanset hvornår det er taget: ellers blev der aldrig spurgt.
            svaret_at = db.scalar(select(func.max(Verdict.decided_at)).where(
                Verdict.product_ean == ean, Verdict.basis == Basis.MANUAL.value))
            if svaret_at is not None and f.taget_at <= svaret_at:
                f.taget_at = nu
            f.noegle = noegle
            db.add(f)
            # Også den familie, der har svaret ud fra det gamle billede: varen er fælles, og er
            # opskriften ny, gælder det dem mest.
            har_svaret = db.scalars(select(Verdict.household_id).where(
                Verdict.product_ean == ean, Verdict.basis == Basis.MANUAL.value).distinct()).all() if slags == "deklaration" else []
            for h in dict.fromkeys([*(p["hh"] for p in _valgte(db, user)), *sorted(har_svaret)]):
                if slags == "deklaration" and db.scalar(select(func.count()).select_from(Verdict).where(
                        Verdict.household_id == h, Verdict.product_ean == ean, Verdict.basis == Basis.MANUAL.value)):
                    _queue(db, h, ean, "nyt_foto")
                elif h != hh.id:            # billedet er hendes egen families; de andre skal også have varen
                    _queue(db, h, ean, "maybe_hit")
                besked.varsl(db, h, ean, user)
            db.commit()
            break
        except Exception as e:
            db.rollback()
            # To første billeder af den samme nye vare på én gang: den anden
            # nåede at oprette varen, så nu findes den.
            if isinstance(e, IntegrityError) and not sidste:
                continue
            (mappe / fil).unlink(missing_ok=True)
            (mappe / mini_fil).unlink(missing_ok=True)
            raise
    from .ocr_klient import forlaes

    # Læs den nu, ikke først når nogen spørger: dagplejerens billeder er så klar, når familien åbner
    # »Mangler svar«. Også forsiden af en vare med et navn: dér står butikkens logo (0.78.0).
    forlaes(mappe / fil, prio=0 if slags == "deklaration" else 1)
    foto_id = f.id
    # En ny vare findes først nu, så scannet() kunne ikke give den butikken. Ventede billedet længe, står hun der ikke mere.
    if ny_vare and alder < 3600:
        _i_haanden(db, user, ean)
    return {
        "ok": True,
        "slags": slags,
        "foto_id": foto_id,
        "fotos": _foto_svar(db, ean, user),
    }


@app.get("/api/products/{ean}/foto/{slags}")
def hent_foto(ean: str, slags: str, mini: bool = False, db: Session = Depends(get_session, scope="function")):
    """Åben læsning som resten — der er ingen personoplysninger i et
    billede af en pakke rugbrød. Findes der flere billeder af samme
    slags (siden 0.21.0), er det det NYESTE — se hent_bestemt_foto()
    for et bestemt billede."""
    ean, slags = _rens(ean, slags)
    f = db.scalar(
        select(ProductPhoto)
        .where(
            ProductPhoto.product_ean == ean,
            ProductPhoto.slags == slags,
        )
        .order_by(ProductPhoto.taget_at.desc(), ProductPhoto.id.desc())
        .limit(1)
    )
    if f is None:
        raise HTTPException(404, "intet billede")
    return _send_foto(f, mini)


@app.get("/api/products/{ean}/foto/{slags}/{foto_id}")
def hent_bestemt_foto(
    ean: str,
    slags: str,
    foto_id: int,
    mini: bool = False,
    db: Session = Depends(get_session, scope="function"),
):
    """Samme åbne læsning som ovenfor, men ÉT bestemt billede — tilføjet
    i 0.21.0, da et (vare, slags)-par ikke længere peger på præcis ét
    foto."""
    ean, slags = _rens(ean, slags)
    f = db.scalar(
        select(ProductPhoto).where(
            ProductPhoto.id == foto_id,
            ProductPhoto.product_ean == ean,
            ProductPhoto.slags == slags,
        )
    )
    if f is None:
        raise HTTPException(404, "intet billede")
    return _send_foto(f, mini)


@app.get("/api/products/{ean}/fotos")
def alle_fotos(
    ean: str,
    # Åben som resten af fotoruterne (hent_foto/hent_bestemt_foto): et
    # billede af en pakke bærer ingen personoplysninger. Sessionen er
    # VALGFRI — den bruges kun til at gate `taget_af` (kun familien) og
    # `kan_slette` (altid False for en anonym kalder; ellers beregnet af
    # samme regel som slet_foto() selv håndhæver).
    bruger: User | None = Depends(current_user),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Alle billeder af varen, ikke kun det nyeste pr. slags — grundlaget
    for en gennemgang, hvor en curator rydder op i ældre billeder, og en
    bidragyder finder sit eget for at slette det igen.

    `_foto_svar()` (kun det NYESTE pr. slags, brugt af det lille galleri
    på scan-kortet og af /api/scan/{ean}) er URØRT af denne rute.
    """
    ean = "".join(ch for ch in ean if ch.isdigit())
    if not 8 <= len(ean) <= 14:
        raise HTTPException(400, "stregkoden ser ikke rigtig ud")
    return {
        "nyeste": _foto_svar(db, ean, bruger),
        "alle": _alle_fotos_svar(db, ean, bruger),
    }


@app.delete("/api/products/{ean}/foto/{slags}/{foto_id}")
def slet_foto(
    ean: str,
    slags: str,
    foto_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Curator og admin må slette et hvilket som helst foto — det er dem,
    der rydder op ved gennemgang. En bidragyder (require_user, ikke
    require_curator) må kun slette sit EGET: hun sender billeder ind til
    et åbent internet uden mulighed for at fortryde ellers. Ejerskabet
    afgøres af `taget_af_user_id`, ikke navnestrengen `taget_af` — to
    hjælpere med samme fornavn må ikke kunne slette hinandens billeder.
    """
    ean, slags = _rens(ean, slags)
    # Samme lås som i confirm(): to, der sletter hver sin forside på én gang, så
    # ellers begge den andens.
    db.get(Product, ean, with_for_update=True)
    f = db.scalar(
        select(ProductPhoto).where(
            ProductPhoto.id == foto_id,
            ProductPhoto.product_ean == ean,
            ProductPhoto.slags == slags,
        )
    )
    if f is None:
        raise HTTPException(404, "intet billede")
    if not _foto_kan_slette(f, user, _er_ejer(db, user)):
        raise HTTPException(403, "du kan kun slette billeder, du selv eller din familie har taget")
    if _skal_blive(db, f):
        raise HTTPException(409, "Tag et nyt billede af forsiden, før du sletter det sidste.")
    fil = f.fil
    db.delete(f)
    db.commit()
    _slet_fotofiler(fil)
    return {"ok": True}


@app.delete("/api/products/{ean}")
def slet_vare(
    ean: str,
    _: User = Depends(require_ejer),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Slet en vare, der ikke laves mere: domme, billeder, tekst og kø-post.
    Uigenkaldeligt. Scannes stregkoden igen, begynder varen forfra som
    ubekræftet — sletning kan altså aldrig gøre noget grønt.

    require_ejer: det er det eneste sted, andres bekræftelser kan forsvinde, og siden 0.65.0
    kan de være en anden families.
    """
    ean = "".join(ch for ch in ean if ch.isdigit())
    # Varen låses først, i samme rækkefølge som confirm() og slet_foto(). Ellers
    # kan to, der rører den samme vare på én gang, vente på hinanden.
    p = db.get(Product, ean, with_for_update=True)
    if p is None:
        raise HTTPException(404, "varen findes ikke")
    # RETURNING, ikke et opslag først: et billede, der lander imellem de to,
    # ville miste sin række, men blive liggende på disken.
    filer = db.scalars(
        delete(ProductPhoto).where(ProductPhoto.product_ean == ean)
        .returning(ProductPhoto.fil)
    ).all()
    for model in (Verdict, ReviewItem, ProductIngredient, Gentjek, Svarlog, ProductButik):
        db.execute(delete(model).where(model.product_ean == ean))
    db.delete(p)
    db.commit()
    # Først når databasen har sagt ja: en fil uden række er spildplads, en
    # række uden fil er et billede, der ser ud til at findes.
    for fil in filer:
        _slet_fotofiler(fil)
    return {"ok": True}


class NavnIn(BaseModel):
    # max_length matcher kolonnen (String(400)) — uden den blev et for
    # langt navn før stille afkortet (navn[:400]) i stedet for afvist.
    name: str = Field(min_length=1, max_length=400)


class LoesIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


def _rent_navn(navn: str) -> str:
    """Uden usynlige tegn: et nul-tegn kan Postgres ikke gemme, og resten skjuler noget."""
    return " ".join("".join(c for c in navn if c.isprintable() or c.isspace()).split())


def _loest_navn(navn: str) -> str:
    """To navne på den samme frugt? Store bogstaver og ekstra mellemrum tæller ikke."""
    return " ".join(navn.split()).casefold()


def _husets_slugs(db: Session, hh_id: int) -> list[str]:
    prof = db.scalar(select(Profile).where(Profile.household_id == hh_id))
    return [s for s in (_active_slugs(db, prof.id) if prof else RULES.allergens) if s in RULES.allergens]


def _loes_mangler_svar(db: Session, hh_id: int, p: Product) -> bool:
    """Rød er et svar, og det er grøn også. Alt andet mangler et."""
    return aggregate(_verdict_rows(db, hh_id, p, _husets_slugs(db, hh_id), None, _husets_spor_valg(db, hh_id))[1]) in (
        "caution", "unverified")


@lru_cache(maxsize=2048)
def _loes_er_roed(navn: str, slugs: tuple[str, ...], valg: frozenset[tuple[str, str]]) -> bool:
    """Er en frugt, ingen har svaret på, rød af sig selv? Husket: listen hentes efter hver
    scanning, og 137 navne koster et halvt sekund at prøve forfra."""
    p = Product(ean="99999000000000", navn_manuelt=navn, ingredients_text=navn, ingredients_hash=ingredients_hash(navn))
    return aggregate(_verdict_rows(None, 0, p, list(slugs), {}, dict(valg))[1]) == "unsafe"


@app.post("/api/loese")
def opret_loes(
    body: LoesIn,
    user: User = Depends(require_user),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Frugt og grønt uden stregkode: kun et navn. Allergilisten prøves på navnet, så
    »Bananer« er rød for den, der ikke tåler banan, uden at nogen svarer. Alt andet skal
    et menneske svare på, præcis som ved en vare i en pakke.

    Findes den i forvejen, er det den, man får. Også en bidragyder må: dagplejeren
    spørger om en mango, og familien svarer.
    """
    navn = _rent_navn(body.name)
    if not re.search(r"[^\W\d_]{2}", navn):
        raise HTTPException(400, "Skriv, hvad det er, fx mango.")
    familier = list(dict.fromkeys(p["hh"] for p in _valgte(db, user)))
    for forsoeg in range(5):
        alle = db.scalars(select(Product).where(Product.ean.like("99999%")).order_by(Product.ean)).all()
        alle = [p for p in alle if _er_loes(p.ean)]
        for p in alle:
            if _loest_navn(p.navn_manuelt or "") == _loest_navn(navn):
                for h in familier:
                    if _loes_mangler_svar(db, h, p):        # nogen spørger om netop den
                        _queue(db, h, p.ean, "loes")
                        besked.varsl(db, h, p.ean, user)
                db.commit()
                return {"ean": p.ean, "ny": False}
        p = Product(ean=f"99999{max([int(x.ean[5:]) for x in alle] + [EGNE_FRA]) + 1:09d}")
        try:
            db.add(p)
            _saet_loest_navn(db, p, navn)
            for h in familier:
                if _loes_mangler_svar(db, h, p):
                    _queue(db, h, p.ean, "loes")        # rød er et svar; resten mangler et
                    besked.varsl(db, h, p.ean, user)
            db.commit()
            return {"ean": p.ean, "ny": True}
        except IntegrityError:
            db.rollback()       # en anden fik nummeret imens
    raise HTTPException(503, "Prøv igen om lidt.")


@app.post("/api/products/{ean}/navn")
def saet_produktnavn(
    ean: str,
    body: NavnIn,
    user: User = Depends(require_curator),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Navnet på en vare, familien selv skriver ind — den naturlige plads er
    bekræftelsesskærmen, når I sidder med forsidefotoet af en stregkode,
    Open Food Facts ikke kender. Gemmes i `product.navn_manuelt`, IKKE i
    `product.name` (OFF's eget felt, se _ensure_product()): navngiver
    OFF varen senere, skal familiens eget navn stadig vinde i visningen
    (se _visningsnavn()), ikke blive overskrevet af OFF's gæt. BEVIDST en
    egen rute og ikke en del af /confirm: at navngive en vare afgør ingen
    dom, og bekræftelsesruten hører til allergen-domænet.

    Opretter varen, hvis den ikke findes endnu — ligesom /confirm og
    gem_foto allerede gør. Uden det mistede en forælder, der navngav OG
    tastede en hel deklaration ind på en ukendt EAN, ALT arbejdet på en
    404: frontend gemmer navnet FØR dommene (se saveConfirm() i
    app/static/index.html), og en fejl her stoppede hele gemningen.
    """
    ean = "".join(ch for ch in ean if ch.isdigit())
    if not 8 <= len(ean) <= 14:
        raise HTTPException(400, "stregkoden ser ikke rigtig ud")
    navn = _rent_navn(body.name)
    if not navn:
        raise HTTPException(400, "navnet må ikke være tomt")
    product = db.get(Product, ean, with_for_update=True)
    if _er_loes(ean):
        if product is None:
            raise HTTPException(404, "varen findes ikke")
        if _loest_navn(navn) != _loest_navn(product.navn_manuelt or ""):
            # Varen er fælles: en anden families svar må ikke falde, fordi vi retter i navnet.
            if db.scalar(select(Verdict.id).where(Verdict.product_ean == ean, Verdict.household_id != user.household_id).limit(1)):
                raise HTTPException(409, "En anden familie har svaret på den. Tilføj en ny i stedet for at rette navnet.")
            # Et andet navn er en anden frugt, og så er de gamle svar ikke om den.
            for v in db.scalars(select(Verdict).where(Verdict.product_ean == ean)):
                v.modsagt = True
        _saet_loest_navn(db, product, navn)
        db.commit()
        return {"ok": True, "name": navn}
    if product is None:
        product = Product(ean=ean, source="manual")
        db.add(product)
    product.navn_manuelt = navn
    db.commit()
    return {"ok": True, "name": _visningsnavn(product)}


@app.get("/api/products/{ean}/navneforslag")
def hent_navneforslag(
    ean: str,
    _: User = Depends(require_curator),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Appens bud på et navn, til et menneske at godkende, og ordene fra forsiden,
    hvis buddet skal rettes. Uden en læsbar forside gættes der ud fra
    ingredienserne. Gemmer intet: et navn kommer kun fra et menneske.
    """
    ean, slags = _rens(ean, "front")
    if _er_loes(ean):       # dér ER navnet det, der dømmes på; det skal ingen gætte
        return {"navn": None, "kilde": None, "forslag": [], "venter": False}
    f = db.scalar(
        select(ProductPhoto)
        .where(ProductPhoto.product_ean == ean, ProductPhoto.slags == slags)
        .order_by(ProductPhoto.taget_at.desc(), ProductPhoto.id.desc()).limit(1)
    )
    sti = _billedmappe() / f.fil if f is not None else None
    p = db.get(Product, ean)
    ingredienser = p.ingredients_text if p is not None else None
    tekst: str | None = ""
    linjer: list[dict] = []
    if sti is not None and sti.exists():
        from .ocr_klient import forsidemaal, forsidetekst

        tekst = forsidetekst(sti)
        linjer = forsidemaal(sti)
    ordene = navneforslag(tekst)
    # Mærker, I allerede har varer af. »Finton's, Finton's« er to gange det samme.
    maerker = {b.strip() for felt in db.scalars(select(Product.brand).where(Product.brand.is_not(None)).distinct())
               for b in felt.split(",") if len(b.strip()) > 2}
    def er_mad(o: str) -> bool:
        return gruppe(o, _soegenoegle) != ANDET

    # Det, der står størst. Er det ikke noget, vi kan se er mad, får etiketten ordet først.
    stort = stort_navn(linjer, er_mad, sorted(maerker)) if linjer else None
    navn = stort if stort and er_navn_paa_mad(stort, er_mad) else None if stort else samlet_navn(ordene, er_mad, sorted(maerker))
    kilde = "forsiden"
    if navn is None and tekst is not None:
        # Engelsk forside, eller kun et mærke: etiketten siger tit selv, hvad varen er.
        dekl = db.scalar(
            select(ProductPhoto.fil)
            .where(ProductPhoto.product_ean == ean, ProductPhoto.slags == "deklaration")
            .order_by(ProductPhoto.taget_at.desc(), ProductPhoto.id.desc()).limit(1))
        if dekl and (_billedmappe() / dekl).exists():
            from .ocr_klient import forsidetekst

            etiket = forsidetekst(_billedmappe() / dekl)
            if etiket is None:
                tekst = None            # på vej: spørg igen om lidt, i stedet for at gætte nu
            navn, kilde = fra_etiket(etiket, er_mad), "etiketten"
    if navn is None and tekst is not None:
        navn, kilde = (stort, "forsiden") if stort else (gaet_navn(ingredienser), "ingredienserne")
    return {"navn": navn, "kilde": kilde if navn else None, "forslag": ordene, "venter": tekst is None}


@app.post("/api/ocr")
def ocr_declaration(
    image: UploadFile = File(...),
    # require_user, ikke require_curator: en inviteret bidragyder (contributor)
    # skal kunne se, om billedet var læsbart, mens hun står med varen —
    # men OCR sætter aldrig en dom, så det kræver ikke curator-rollen.
    user: User = Depends(require_user),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Foto af varedeklarationen -> tekst. Kører lokalt i containeren; billedet
    forlader ikke serveren og bliver ikke gemt. Resultatet er et forslag,
    som skal rettes igennem i bekræftelsesskærmen.
    """
    valg = _spor_valg(db, user)
    db.close()          # læsningen tager sekunder; hold ikke forbindelsen imens
    data = image.file.read()
    if len(data) > 12 * 1024 * 1024:
        raise HTTPException(413, "Billedet er for stort (max 12 MB).")
    try:
        from PIL import Image

        _ikke_for_stort(Image.open(io.BytesIO(data), formats=BILLEDTYPER))
    except HTTPException:
        raise
    except Exception:
        pass            # ulæseligt: det siger læsningen selv, på sin egen måde
    return _laes(data, valg)


@app.post("/api/products/{ean}/foto/{slags}/{foto_id}/laes")
def laes_gemt_foto(
    ean: str,
    slags: str,
    foto_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Som /api/ocr, men på et billede, der allerede er gemt. Telefonen sendte
    før det samme billede to gange — på butikssignal den dyreste del af
    hele appen. Kopien er i op til 4096 px og q94; OCR læser i 3200.
    """
    ean, slags = _rens(ean, slags)
    f = db.scalar(
        select(ProductPhoto).where(
            ProductPhoto.id == foto_id,
            ProductPhoto.product_ean == ean,
            ProductPhoto.slags == slags,
        )
    )
    sti = _billedmappe() / f.fil if f is not None else None
    if sti is None or not sti.exists():
        raise HTTPException(404, "intet billede")
    aeldre = [_billedmappe() / fil for fil in db.scalars(
        select(ProductPhoto.fil)
        .where(ProductPhoto.product_ean == ean,
               ProductPhoto.slags == "deklaration", ProductPhoto.id != foto_id)
        .order_by(ProductPhoto.taget_at.desc(), ProductPhoto.id.desc()).limit(AELDRE_BILLEDER + 1)
    )] if slags == "deklaration" else []
    valg = _spor_valg(db, user)
    db.close()          # læsningen tager sekunder; hold ikke forbindelsen imens
    from .ocr_klient import laes_foto

    try:
        res = _tjek_laesning(laes_foto(sti), valg)
    except FileNotFoundError:
        raise HTTPException(404, "intet billede")       # slettet imens
    if aeldre:          # også når DETTE billede ikke kunne læses: det gamle fund gælder stadig
        res["aeldre"] = _aeldre_naevner(aeldre, valg)
    return res


# Så mange andre billeder af én vare ses der på. Er der flere, siges det.
AELDRE_BILLEDER = 20


@lru_cache(maxsize=512)
def _naevnt_i(tekst: str, hele: str, valg: frozenset[tuple[str, str]], mere: str = "") -> frozenset[str]:
    """Husket: de gamle billeder ændrer sig ikke, og hver tekst koster op til et sekund."""
    return frozenset(a["slug"] for a in _tjek_tekst(tekst, hele, dict(valg), mere)
                     if a["state"] != State.UNKNOWN.value or a["uden_for"])


def _aeldre_naevner(stier: list[Path], valg: dict[str, str]) -> dict:
    """
    Hvad nævnte de ANDRE billeder af ingredienserne? En lang liste om et hjørne er to
    billeder, og nævner kun det ene mælk, må det andet ikke få appen til at foreslå
    »fri«. Appen huskede det kun, til den blev genindlæst (0.39.0).

    Kun det, der er læst i forvejen: her ventes der ikke. Et ulæst bliver bestilt.
    """
    from .ocr_klient import gemt_laesning

    naevner: set[str] = set()
    venter = 0
    # Dem, der ikke blev plads til, er lige så usete som dem, der ikke kunne læses.
    ulaeselige = max(0, len(stier) - AELDRE_BILLEDER)
    for sti in stier[:AELDRE_BILLEDER]:
        if not sti.exists():
            continue
        hvad, d = gemt_laesning(sti)
        venter += hvad == "venter"
        ulaeselige += hvad == "ulæseligt"
        if d is not None:
            naevner |= _naevnt_i(d.get("text") or "", d.get("raw") or "", frozenset(valg.items()), d.get("mere") or "")
            # Samme krav som til det nyeste billede (`daarligt` i index.html): en
            # læsning, ingen kan stole på, må ikke tælle som »intet nævnt«.
            ulaeselige += (d.get("confidence", 0) < 65 or not (d.get("text") or "").strip()
                           or d.get("found_section") is False or bool(d.get("huller")))
    return {"naevner": sorted(naevner), "venter": venter, "ulaeselige": ulaeselige}


class TjekIn(BaseModel):
    # Målt på familiens 332 billeder: den længste etiket er 3.899 tegn og det længste
    # ord 94. Gættet i motoren koster kvadratisk på ét langt ord, så det får sit eget loft.
    text: str = Field(max_length=6_000)


@app.post("/api/tjek")
def tjek_tekst(body: TjekIn, user: User = Depends(require_curator), db: Session = Depends(get_session, scope="function")):
    """
    Den samme prøve som på et billede, men på en tekst, nogen har rettet i. Gemmer
    intet og svarer aldrig »fri«: motoren kan kun sige, hvad den fandt.

    Med OCR-tolerance, fordi teksten næsten altid ER læst af et billede, og kun ét
    ord er rettet.
    """
    # Delt som motoren deler: »majs,vand,salt« er tre ord, ikke ét.
    lange = [len(o) for o in re.findall(r"[^\s,;.:()]+", body.text) if len(o) > 40]
    if max(lange, default=0) > 120 or sum(lange) > 1_200:
        raise HTTPException(422, "teksten har ord, der er for lange til at være rigtige")
    return {"allergens": _tjek_tekst(body.text, "", _spor_valg(db, user))}


def _laes(data: bytes, valg: dict[str, str]) -> dict:
    from .ocr_klient import laes_deklaration

    return _tjek_laesning(laes_deklaration(data), valg)


def _tjek_laesning(res: dict, valg: dict[str, str]) -> dict:
    if not res.get("ok"):
        return res

    # Porten mod falske røde kryds født af grafik-støj: et rødt kryds fra
    # vrøvl lærer folk at ignorere de røde kryds.
    #
    # Den gælder KUN Tesseract-vejen. De to motorers konfidenstal betyder
    # ikke det samme: målt på familiens fotos scorer OCR-tjenesten 96-98 %
    # på alt — også det, Tesseract læste som volapyk — fordi tallet er
    # tegngenkendelsens sikkerhed, ikke "læste jeg det rigtige". Til
    # gengæld finder den slet ingen linjer i ren støj, og tom tekst sender
    # klienten videre til Tesseract. Porten ville derfor aldrig udløses
    # for tjenesten, og en fælles tærskel ville kun være til pynt.
    if res.get("engine") != "rapidocr" and res["confidence"] < 45:
        # Teksten med: den er tilfældige tegn, og den blev gemt som varens
        # ingredienser (et sløret glas nutella, 0.54.0). Hellere »kunne ikke læses«.
        return {"ok": False, "engine": res.get("engine"), "confidence": res["confidence"],
                "error": "Billedet er for utydeligt til at blive læst."}

    # Kør teksten gennem matcheren med OCR-tolerance slået til, så
    # bekræftelsesskærmen kan pege på hvad der skal efterses. Tesseract
    # laver "skummetmaalkspulver" ud af "skummetmælkspulver", og eksakt
    # matchning ville tabe det.
    res["allergens"] = _tjek_tekst(res["text"], res.get("raw") or "", valg, res.pop("mere", ""))
    return res


def _tjek_tekst(tekst: str, hele: str, valg: dict[str, str], mere: str = "") -> list[dict]:
    """`mere`: en anden læsning af det samme billede. Alt, den nævner, også spor og fejllæste
    ord, skal ses efter, når `tekst` ikke selv siger det."""
    ud = []
    for slug, rule in RULES.allergens.items():
        v = _doem(slug, tekst, valg, ocr=True)
        uden_for, loest = _uden_for(slug, v, tekst, hele, valg.get(slug) != "spor_ok")
        ud.append(
            {
                "slug": slug,
                "name": rule["meta"]["name_da"],
                "state": v.state.value,
                "basis": v.basis.value,
                "evidence": [asdict(h) for h in v.hits],
                # Fuzzy-træf er gæt. Frontend skal sige "ligner", ikke "er".
                "approximate": v.basis.value == "ocr_fuzzy",
                "uden_for": uden_for,
                # Er alt, der er fundet, en ingrediens, der KAN skjule det (»starterkultur«)? Hverken
                # allergenet selv eller et spor. Se svaretMedBilledet() i index.html.
                # Også når det andet står uden for udklippet: sporsætningen er tit det, der bliver klippet fra.
                "kun_maaske": loest and (bool(uden_for) or v.basis == Basis.TEXT_MAYBE),
            }
        )
    if mere:
        for a, b in zip(ud, _tjek_tekst(mere, "", valg)):
            nyt = b["state"] == State.CONTAINS.value or (b["state"] != State.UNKNOWN.value and a["state"] == State.UNKNOWN.value)
            if nyt and a["state"] != State.CONTAINS.value and not a["uden_for"]:
                a["uden_for"] = next((h["excerpt"] for h in b["evidence"] if h.get("excerpt")), None) or a["name"]
                a["kun_maaske"] = b["kun_maaske"]
            elif b["basis"] not in _INTET_ELLER_MAASKE:
                a["kun_maaske"] = False         # den anden læsning så allergenet selv eller et spor
    return ud


_INTET_ELLER_MAASKE = (Basis.NO_TEXT, Basis.NOT_FOUND_IN_TEXT, Basis.FREMMED_SPROG, Basis.TEXT_MAYBE)


def _uden_for(slug: str, v, udklip: str, hele: str, spor: bool = True) -> tuple[str | None, bool]:
    """
    Står allergenet på pakken, men uden for det, appen klippede ud? Og er det kun en ingrediens,
    der KAN skjule det?

    Udklippet er et gæt på, hvor ingredienslisten står. På et rigtigt foto
    var linjerne læst i omvendt rækkefølge, og »jordgubb/jordbær« lå FØR
    »Ingredienser:« — så det blev klippet væk, og appen sagde ingenting om
    jordbær. Derfor læses hele teksten også, og et fund dér gives videre med
    sit eget navn: det kan lige så godt være en opskrift (»nyd med ost«)
    eller reklame, så det er ikke et fund i listen og sætter ingen knap.

    Uden det frie gæt (gaet=False). På hele pakketeksten gav det på 332
    rigtige fotos 49 falske for hvert rigtigt: adresser, næringstabeller og
    datomærkning ligner allergener langt oftere end ingredienser gør.
    """
    if v.state == State.CONTAINS or not hele or hele == udklip:
        return None, v.basis in _INTET_ELLER_MAASKE
    u = RULES.evaluate(slug, hele, ocr=True, gaet=False, spor=spor)
    if u.state != State.CONTAINS:
        # »Yoghurtkultur« er gul, ikke tavs, også når den står udenfor.
        # Hele teksten har også udklippet i sig: står ordet dér, er det sagt.
        s = RULES.skal_ses_efter(slug, hele, ocr=True)
        return (s.excerpt if s and not RULES.skal_ses_efter(slug, udklip, ocr=True) else None,
                v.basis in _INTET_ELLER_MAASKE and u.basis in _INTET_ELLER_MAASKE)
    h = u.hits[0]
    if u.basis == Basis.TEXT_MATCH:
        return h.excerpt, False
    # Et fejllæst ord citeres ellers alene; her skal sammenhængen med.
    return normalize(hele)[max(0, h.start - 28):h.end + 28].strip(), False


@app.get("/api/korpus")
def korpus(
    # require_user, IKKE require_curator: en dedikeret, lav-rettighed
    # konto til OCR-arbejdet (rollen `contributor`) skal kunne læse
    # korpusset — men den kan aldrig bekræfte en vare, og læsning her
    # ændrer intet. Se ROADMAP.md, "rigtige fotos til OCR-arbejdet".
    #
    # IKKE fordi noget her er nyt hemmeligt: hvert foto og hver
    # deklarationstekst kan allerede hentes anonymt ét ad gangen
    # (foto-ruterne, /api/scan), og /api/soeg?q= udleverer i forvejen
    # alle EAN'er uden login — "kender ikke hver EAN i forvejen" er altså
    # ingen reel beskyttelse. require_user her er den forsigtige standard
    # for en NY rute (start lukket), og det eneste, den reelt sparer en
    # fremmed for, er at skulle kalde flere ruter i stedet for én.
    user: User = Depends(require_user),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Korpus til at måle OCR-arbejdet mod virkeligheden i stedet for mod
    opdigtet tekst: hver vare med mindst ét eget foto ELLER en
    deklarationstekst.

    `deklaration_gik_gennem_bekraeftelse` (product.source == "manual") er
    IKKE et facit — det siger kun, at rækkens seneste skrivning gik
    gennem POST .../confirm, ikke om mennesket rettede et eneste tegn (et
    ombytteligt tryk på "Gem" gemmer OCR-teksten ordret), og heller ikke
    om et senere baggrunds-genhentning fra Open Food Facts (hver 14.
    dag, se _ensure_product()) siden har vippet den tilbage til falsk,
    selvom teksten stadig er den, mennesket tastede — `_ensure_product()`
    sætter `source = "off"` ubetinget ved enhver frisk hentning, uanset om
    OFF faktisk havde en ingrediensliste denne gang. Brug feltet som en
    grov sortering, ikke som et bevis. Den rigtige herkomst (hvornår
    NETOP denne tekst sidst blev bekræftet, uafhængigt af produktrækkens
    øvrige felter) er ikke bygget — den hører til allergen-domænet, fordi
    den ligger tæt på confirm()-ruten.

    BEVIDST UDELADT: `taget_af`/`taget_af_user_id`. Det er en voksens
    navn, det er irrelevant for OCR-arbejdet, og et felt, der ikke
    udleveres her, kan ikke lække. Tilføj det ikke, heller ikke i god tro.
    """
    if user.household_id != default_household(db).id:
        raise HTTPException(403, "Det kan kun den, der driver appen.")

    fotos_ved_ean: dict[str, list[ProductPhoto]] = {}
    for f in db.scalars(
        select(ProductPhoto)
        .order_by(ProductPhoto.taget_at, ProductPhoto.id)
    ):
        fotos_ved_ean.setdefault(f.product_ean, []).append(f)

    eaner = set(fotos_ved_ean)
    for p in db.scalars(select(Product).where(Product.ingredients_text.isnot(None))):
        if p.ingredients_text.strip():
            eaner.add(p.ean)

    produkter = {
        p.ean: p
        for p in db.scalars(select(Product).where(Product.ean.in_(eaner)))
    }

    ud = []
    for ean in sorted(eaner):
        p = produkter.get(ean)
        ud.append(
            {
                "ean": ean,
                "navn": _visningsnavn(p) if p else None,
                "deklaration": p.ingredients_text if p else None,
                "deklaration_gik_gennem_bekraeftelse": bool(p and p.source == "manual"),
                "fotos": [
                    {"id": f.id, "slags": f.slags,
                     "url": f"/api/products/{ean}/foto/{f.slags}/{f.id}"}
                    for f in fotos_ved_ean.get(ean, [])
                ],
            }
        )
    return ud


# --------------------------------------------------------------------------
# Licens og kreditering (ODbL kræver det — se NOTICE.md)
# --------------------------------------------------------------------------


@app.get("/api/attribution")
def attribution(db: Session = Depends(get_session, scope="function")):
    n_off = db.scalar(
        select(func.count()).select_from(Product).where(Product.source == "off")
    )
    n_own = db.scalar(select(func.count()).select_from(Verdict))
    return {
        # Alle varer, til bunden af siden. `records` herunder er kun dem, hvis tekst
        # stadig er OFF's: en bekræftet vare er familiens egen.
        # Frugt og grønt, der bare ligger der fra start, tæller først, når den er svaret.
        "varer": db.scalar(select(func.count()).select_from(Product).where(or_(
            Product.ean.not_like("99999%"), Product.ean.in_(select(Verdict.product_ean))))),
        "data_sources": [
            {
                "name": "Open Food Facts",
                "url": "https://openfoodfacts.org",
                "licence": "ODbL 1.0",
                "licence_url": "https://opendatacommons.org/licenses/odbl/1-0/",
                "covers": "Produktnavne, mærker, ingredienslister, allergen-tags",
                "records": n_off,
            },
            {
                "name": "Produktbilleder fra Open Food Facts",
                "licence": "CC BY-SA 3.0",
                "licence_url": "https://creativecommons.org/licenses/by-sa/3.0/",
                "covers": "Billeder vist ved siden af varer",
            },
        ],
        "own_work": {
            "covers": "Jeres manuelle domme og noter. Ikke afledt af Open Food Facts.",
            "records": n_own,
            "note": "Ligger i en separat tabel, så de to datasæt kan skilles ad "
                    "hvis produktcachen nogensinde skal deles under ODbL.",
        },
        "software": "Se NOTICE.md i kildekoden.",
    }


@app.get("/api/version")
def version():
    return {"version": VERSION}


@app.get("/api/diagnostik")
def diagnostik(
    # require_curator, ikke require_user: en inviteret bidragyder (contributor)
    # skal ikke kunne se serversti, antal brugere eller rå OFF-fejl.
    user: User = Depends(require_curator),
    db: Session = Depends(get_session, scope="function"),
):
    """
    Til fejlsøgning når "der sker ikke noget": hvilken database kigger
    appen i, er der data i den, og kan Open Food Facts nås fra
    containeren? Se fejlsøgningsafsnittet i deploy/UNRAID.md.
    """
    from .db import DATA_DIR, DATABASE_URL

    if user.household_id != default_household(db).id:
        raise HTTPException(403, "Det kan kun den, der driver appen.")

    motor = "postgres" if DATABASE_URL.startswith("postgresql") else "sqlite"
    info = {
        "version": VERSION,
        "database": {
            "motor": motor,
            "sti": str(DATA_DIR / "allergiscan.db") if motor == "sqlite" else "postgres-containeren",
            "skrivbar": os.access(DATA_DIR, os.W_OK) if motor == "sqlite" else True,
            "produkter": db.scalar(select(func.count()).select_from(Product)),
            "domme": db.scalar(select(func.count()).select_from(Verdict)),
            "brugere": db.scalar(select(func.count()).select_from(User)),
        },
    }
    from .ocr_klient import SENESTE

    info["laesninger"] = list(SENESTE)
    try:
        with httpx.Client(timeout=4.0, headers={"User-Agent": off.UA}) as c:
            r = c.head(off.BASE)
        info["off"] = {"kan_naas": True, "status": r.status_code}
    except Exception as e:
        info["off"] = {"kan_naas": False, "fejl": str(e)}
    return info


@app.get("/api/changelog")
def changelog():
    """Release notes som ren tekst — frontend viser dem under »Nyheder«."""
    path = Path(__file__).resolve().parents[1] / "CHANGELOG.md"
    if not path.exists():
        return PlainTextResponse("Ingen release notes fundet.", status_code=404)
    return PlainTextResponse(path.read_text(encoding="utf-8"))


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/")
def index(request: Request):
    # Spørg hver gang (304, når den er uændret): en gammel side må ikke overleve
    # en rettelse eller en tilbagerulning på en telefon.
    fil = STATIC / "index.html"
    svar = FileResponse(fil, stat_result=os.stat(fil), headers={"Cache-Control": "no-cache"})
    if svar.headers["etag"].strip('"') in request.headers.get("if-none-match", ""):
        return Response(status_code=304, headers={
            "etag": svar.headers["etag"], "Cache-Control": "no-cache"})
    return svar


@app.get("/besked-sw.js")
def besked_script():
    """Skal ligge i roden for at gælde hele appen. Hentes frisk, så en rettelse når ud."""
    return FileResponse(STATIC / "besked-sw.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})


mimetypes.add_type("application/manifest+json", ".webmanifest")


class _Statisk(StaticFiles):
    """vendor/ hentes med ?v= i adressen, så telefonen må beholde den i et år.
    Uden det hentede iPhone stregkodelæseren (400 kB) igen og igen."""

    async def get_response(self, path, scope):
        r = await super().get_response(path, scope)
        if path.startswith("vendor/") and scope.get("query_string") and r.status_code == 200:
            r.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return r


app.mount("/static", _Statisk(directory=STATIC), name="static")
