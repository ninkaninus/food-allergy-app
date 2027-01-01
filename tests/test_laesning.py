"""
0.31.0: et billede læses, når det modtages, og kun én gang. Og scan-svaret
siger, om familien allerede har varen.
"""
import hashlib
import io
import pathlib
import threading
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

import app.main as m
from app import ocr_klient as k
from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.models import Product, User

ROD = pathlib.Path(__file__).resolve().parents[1]
PW, EAN = "korrekt-hest-batteri-haefteklamme", "5700000000956"


@pytest.fixture
def som(monkeypatch):
    init_db()
    ud = {"anonym": TestClient(m.app)}
    with SessionLocal() as db:
        for rolle in ("contributor", "admin"):
            if not db.scalar(select(User).where(User.email == f"laes-{rolle}@example.dk")):
                db.add(User(household_id=default_household(db).id, email=f"laes-{rolle}@example.dk",
                            name=rolle, password_hash=hash_password(PW), role=rolle))
        db.commit()
    for rolle in ("contributor", "admin"):
        ud[rolle] = TestClient(m.app)
        assert ud[rolle].post("/api/auth/login", json={
            "email": f"laes-{rolle}@example.dk", "password": PW}).status_code == 200
    ud["laest"] = []
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: ud["laest"].append(len(data)) or {
        "ok": True, "engine": "rapidocr", "confidence": 97, "text": "Ingredienser: mel, skummetmælk, salt."})
    k.SENESTE.clear()
    monkeypatch.setattr(k, "_nede_til", 0.0)
    yield ud
    k._koe.join()
    ud["admin"].delete(f"/api/products/{EAN}")


def _send(c, slags="deklaration"):
    b = io.BytesIO()
    Image.new("RGB", (600, 400), "white").save(b, "JPEG")
    r = c.post(f"/api/products/{EAN}/foto?slags={slags}", files={"image": ("x.jpg", b.getvalue(), "image/jpeg")})
    assert r.status_code == 200
    k._koe.join()
    return r.json()["foto_id"]


def _laes(c, i):
    return c.post(f"/api/products/{EAN}/foto/deklaration/{i}/laes").json()


def _filer():
    return sorted(p.name for p in m._billedmappe().iterdir() if EAN in p.name)


def test_billedet_laeses_ved_modtagelsen_og_kun_een_gang(som):
    i = _send(som["contributor"])
    assert len(som["laest"]) == 1, "dagplejerens billede er klar, før familien åbner det"
    for _ in range(3):
        d = _laes(som["admin"], i)
    assert len(som["laest"]) == 1
    assert {a["slug"]: a["state"] for a in d["allergens"]}["maelkeprotein"] == "contains"


def test_forsiden_laeses_kun_naar_varen_mangler_et_navn(som):
    """Til navneforslag (0.35.0). Har varen et navn, er der intet at bruge den til."""
    _send(som["contributor"], "front")
    assert len(som["laest"]) == 1
    som["admin"].post(f"/api/products/{EAN}/navn", json={"name": "Majs"})
    _send(som["contributor"], "front")
    assert len(som["laest"]) == 1


def test_navneforslag_kommer_fra_forsiden_og_gemmer_intet(som, monkeypatch):
    sti = f"/api/products/{EAN}/navneforslag"
    assert som["admin"].get(sti).json() == {"navn": None, "kilde": None, "forslag": [], "venter": False}, "ukendt vare"
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: {
        "ok": True, "engine": "rapidocr", "confidence": 97,
        "text": "REMA1000\nPLANTE\nMARGARINE 60\nVORES PLANTEMARGARINE KAN\n400ge\nPRODUCERET"})
    _send(som["contributor"], "front")
    assert som["admin"].get(sti).json() == {
        "navn": "Plantemargarine", "kilde": "forsiden", "forslag": ["REMA 1000", "plante", "margarine"], "venter": False}
    assert som["contributor"].get(sti).status_code == 403
    assert som["anonym"].get(sti).status_code == 401
    with SessionLocal() as db:
        assert db.get(Product, EAN).visningsnavn is None, "et forslag er ikke et navn"


def test_det_stoerste_paa_forsiden_er_navnet(som, monkeypatch):
    """Ordet kendes ikke, men det er størst. Uden målene (en ældre læsning) er det som før."""
    svar = {"ok": True, "engine": "rapidocr", "confidence": 97, "text": "La Campagna\nMORTADELLA\nProduced in Italy"}
    svar["maal"] = [{"t": "MORTADELLA", "s": .99, "h": .1, "b": .6, "x": .5, "y": .3},
                    {"t": "La Campagna", "s": .99, "h": .06, "b": .3, "x": .5, "y": .15}]
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: dict(svar))
    sti = f"/api/products/{EAN}/navneforslag"
    _send(som["admin"], "front")
    som["admin"].get(sti)
    k._koe.join()
    d = som["admin"].get(sti).json()
    assert (d["navn"], d["kilde"]) == ("Mortadella, La Campagna", "forsiden")
    del svar["maal"]
    _send(som["admin"], "front")
    som["admin"].get(sti)
    k._koe.join()
    assert som["admin"].get(sti).json()["navn"] is None


@pytest.mark.parametrize("maal", ["x", [1, None], [{"t": "SKINKE"}], [{"t": "SKINKE", "s": 1, "h": "stor", "b": 1, "x": 0, "y": 0}],
                                  [{"t": None, "s": 1, "h": .1, "b": .1, "x": .5, "y": .5}], [{"t": "A" * 9000, "s": 1, "h": .1, "b": .1, "x": .5, "y": .5}] * 90])
def test_maerkelige_maal_giver_aldrig_en_fejl(som, monkeypatch, maal):
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: {"ok": True, "engine": "rapidocr", "confidence": 97, "text": "x", "maal": maal})
    _send(som["admin"], "front")
    sti = f"/api/products/{EAN}/navneforslag"
    som["admin"].get(sti)
    k._koe.join()
    assert som["admin"].get(sti).status_code == 200


def test_loes_frugt_faar_aldrig_et_navn_foreslaaet(som):
    assert som["admin"].get("/api/products/99999000000101/navneforslag").json() == {
        "navn": None, "kilde": None, "forslag": [], "venter": False}


def test_engelsk_forside_saa_siger_etiketten_navnet(som, monkeypatch):
    tekst = {"nu": "Hazelnut &\nCocoa spread\nVEMONDO"}
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: {"ok": True, "engine": "rapidocr", "confidence": 97, "text": tekst["nu"]})
    sti = f"/api/products/{EAN}/navneforslag"
    _send(som["admin"], "front")
    som["admin"].get(sti)
    k._koe.join()
    tekst["nu"] = "Laktosefri nødde- og\nkakaocreme. Ingredienser: sukker, rapsolie"
    _send(som["admin"])
    d = som["admin"].get(sti).json()
    assert (d["navn"], d["kilde"], d["venter"]) == ("Laktosefri nødde- og kakaocreme", "etiketten", False)


def test_navneforslag_venter_ikke_paa_reservelaeseren(som, monkeypatch):
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: None)
    monkeypatch.setattr(k, "read_declaration", lambda data: pytest.fail("reservelæseren er for langsom til det her"))
    _send(som["admin"], "front")
    kald = []
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: kald.append(1))
    for _ in range(3):
        d = som["admin"].get(f"/api/products/{EAN}/navneforslag").json()
        k._koe.join()
        assert (d["forslag"], d["venter"]) == ([], False)
    assert not kald, "en forside uden tekst læses ikke igen, hver gang listen males"


def test_en_ulaest_forside_bestilles_og_der_ventes_ikke(som, monkeypatch):
    """Taget før 0.35.0, eller appen blev genstartet midt i det hele."""
    _send(som["admin"], "front")
    for f in m._billedmappe().glob(f"{EAN}*.laest.json"):
        f.unlink()
    slip = threading.Event()
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: slip.wait(5) and {
        "ok": True, "engine": "rapidocr", "confidence": 97, "text": "PESTO"})
    sti, start = f"/api/products/{EAN}/navneforslag", time.monotonic()
    for _ in range(3):
        d = som["admin"].get(sti).json()
        assert (d["navn"], d["forslag"], d["venter"]) == (None, [], True)
    assert time.monotonic() - start < 2 and k._koe.qsize() == 0, "bestilt én gang, og ingen ventede"
    slip.set()
    k._koe.join()
    assert som["admin"].get(sti).json() == {"navn": "Pesto", "kilde": "forsiden", "forslag": ["pesto"], "venter": False}


def test_en_laeser_der_var_nede_proeves_igen(som, monkeypatch):
    sti = f"/api/products/{EAN}/navneforslag"
    def nede(data):
        monkeypatch.setattr(k, "_nede_til", time.monotonic() + 60)
    monkeypatch.setattr(k, "_fra_tjeneste", nede)
    _send(som["admin"], "front")
    monkeypatch.setattr(k, "_nede_til", 0.0)
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: {"ok": True, "engine": "rapidocr", "confidence": 97, "text": "PESTO"})
    assert som["admin"].get(sti).json()["venter"] is True
    k._koe.join()
    assert som["admin"].get(sti).json()["navn"] == "Pesto"


def test_deklarationer_laeses_foer_forsider(tmp_path, monkeypatch):
    raekke, slip = [], threading.Event()
    monkeypatch.setattr(k, "_svar", lambda foto: (slip.wait(5), raekke.append(foto.name)))
    for navn, prio in (("igang", 1), ("f1", 1), ("f2", 1), ("d1", 0), ("d2", 0), ("f1", 1)):
        k.forlaes(tmp_path / navn, prio)
        time.sleep(.05)
    slip.set()
    k._koe.join()
    assert raekke == ["igang", "d1", "d2", "f1", "f2"]


@pytest.mark.parametrize("ordene,navn", [
    # Som de blev læst af familiens egne forsider.
    (["REMA 1000", "plante", "margarine"], "Plantemargarine, REMA 1000"),
    (["Campagna", "pesto", "vrosso"], "Pesto rosso, Campagna"),
    (["pasta", "REMA 1000", "skruer", "proueel"], "Pastaskruer, REMA 1000"),
    (["REMA 1000", "kokos", "mælk", "asiatiske kokken"], "Kokosmælk, REMA 1000"),
    (["naturli", "økologisk", "havre", "drik", "rig"], "Økologisk havre drik, Naturli'"),
    (["lise", "stege og bagemargarine"], "Stege og bagemargarine, Lise"),
    (["Ukendt", "volapyk"], None), (["REMA 1000"], None), ([], None),
])
def test_et_helt_navn_med_maerke(ordene, navn):
    from app.navneforslag import samlet
    er_mad = lambda o: m.gruppe(o, m._soegenoegle) != m.ANDET  # noqa: E731
    assert samlet(ordene, er_mad, ["Campagna", "Lise", "Naturli'", "REMA 1000"]) == navn


@pytest.mark.parametrize("tekst,ud", [
    ("OKOLOGISKE\nKIKAERTER\nILAGE\n240g", ["økologiske", "kikærter"]),
    ("JAS\nMIN\nRIS", ["jas", "min", "ris"]),
    ("KarenVolf\nDIGESTIVE\nDIGESTIVE", ["KarenVolf", "digestive"]),
    ("PÀ FULDKORNSDURUMHVEDEMEL\nTIL DINE PASTARETTER\nPERFEKT TIL", []),
    ("STEGE- OG BAGEMARGARINE", ["stege og bagemargarine"]),
    ("UDEN\nPALMEOLIE\nMARGARINE", ["margarine"]), ("FRI FOR\nTILSAT\nSUKKER\nCOLA", ["cola"]),
    ("FRI FOR\nMÆLK\nÆG\nJORDBÆR\nBANAN\nHAVREGURT", ["havregurt"]), ("UDEN\nXYLITOL\nKIKS", ["kiks"]),
    ("FRI FOR\nMÆLK\nÆG\nMARGARINE", ["margarine"]), ("Fri for\nmælk og æg\nKIKS", ["kiks"]), ("MARGARINE\nFRI FOR\nMÆLK\nÆG\nSOJA\nNØDDER\nGLUTEN\nLISE", ["margarine", "lise"]), ("PESTO\nUDEN MÆLK", ["pesto"]),
    ("PAELLA\nCAESAR DRESSING", ["paella", "caesar dressing"]), ("AEG\nMAELK", ["æg", "mælk"]),
    ("", []), (None, []), ("5701234567890\n12 02 2027\nR", []),
])
def test_navneord(tekst, ud):
    from app.navneforslag import forslag
    assert forslag(tekst) == ud


def test_et_aeldre_billede_bliver_husket(som, monkeypatch):
    """En lang liste om et hjørne er to billeder. Kun det første nævner mælk."""
    tekst = {"nu": "Ingredienser: mel, skummetmælk, salt."}
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: tekst["nu"] and {
        "ok": True, "engine": "rapidocr", "confidence": 97, "text": tekst["nu"]})
    a = som["admin"]
    foerste = _send(som["contributor"])
    assert "aeldre" not in _laes(a, foerste), "der er kun ét"
    tekst["nu"] = "Ingredienser: sukker, vand, gær. Kan indeholde spor af æg."
    andet = _send(som["contributor"])
    d = _laes(a, andet)
    assert {x["slug"]: x["state"] for x in d["allergens"]}["maelkeprotein"] == "unknown"
    assert d["aeldre"] == {"naevner": ["maelkeprotein"], "venter": 0, "ulaeselige": 0}
    assert "aeg" in _laes(a, foerste)["aeldre"]["naevner"], "begge veje, også spor"

    # Læst før læseren blev skiftet: det bestilles, og der ventes ikke
    gammel = next(p for p in m._billedmappe().glob(f"{EAN}_deklaration_*.laest.json") if "skummetmælk" in p.read_text())
    gammel.unlink()
    tekst["nu"] = "Ingredienser: mel, skummetmælk, salt."
    assert _laes(a, andet)["aeldre"] == {"naevner": [], "venter": 1, "ulaeselige": 0}
    k._koe.join()
    assert _laes(a, andet)["aeldre"]["naevner"] == ["maelkeprotein"]
    gammel.unlink()
    tekst["nu"] = None
    _laes(a, andet)
    k._koe.join()
    assert _laes(a, andet)["aeldre"] == {"naevner": [], "venter": 0, "ulaeselige": 1}
    # Læst dårligt er ikke det samme som »intet nævnt«, men det, der blev læst, tæller
    k._proevet.clear()
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: {
        "ok": True, "engine": "rapidocr", "confidence": 30, "text": "Ingredienser: mel, m##k, æg"})
    _laes(a, andet)
    k._koe.join()
    assert _laes(a, andet)["aeldre"] == {"naevner": ["aeg"], "venter": 0, "ulaeselige": 1}
    # Slettes det gamle billede, er det glemt
    assert a.delete(f"/api/products/{EAN}/foto/deklaration/{foerste}").status_code == 200
    assert "aeldre" not in _laes(a, andet)


def test_mange_billeder_ses_alle_eller_det_siges(som, monkeypatch):
    tekst = {"nu": "Ingredienser: mel, skummetmælk, salt."}
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: {
        "ok": True, "engine": "rapidocr", "confidence": 97, "text": tekst["nu"]})
    _send(som["contributor"])
    tekst["nu"] = "Ingredienser: sukker, vand, gær."
    for _ in range(7):
        sidste = _send(som["contributor"])
    assert _laes(som["admin"], sidste)["aeldre"] == {"naevner": ["maelkeprotein"], "venter": 0, "ulaeselige": 0}
    monkeypatch.setattr(m, "AELDRE_BILLEDER", 3)
    assert _laes(som["admin"], sidste)["aeldre"]["ulaeselige"] == 1


def test_en_rettet_tekst_tjekkes_igen_og_gemmer_intet(som):
    def tjek(tekst):
        r = som["admin"].post("/api/tjek", json={"text": tekst})
        assert r.status_code == 200
        return {a["slug"]: (a["state"], a["basis"]) for a in r.json()["allergens"]}
    d = tjek("Majs, skummetmaalkspulver. Kan indeholde spor af æg.")
    assert d["maelkeprotein"][0] == "contains" and d["aeg"][0] == "trace_risk"
    assert d["jordbaer"] == ("unknown", "not_found_in_text")
    assert "free" not in {s for s, _ in tjek("Majs, vand, salt").values()}, "appen siger aldrig fri"
    assert som["contributor"].post("/api/tjek", json={"text": "x"}).status_code == 403
    assert som["anonym"].post("/api/tjek", json={"text": "x"}).status_code == 401
    # Loftet over lange ord er det, der holder regnetiden nede. Selve tiden måles ikke
    # her: på en travl maskine ville den fejle uden grund.
    for forkert in ("mel " * 2000, "x" * 121, ("æ" * 100 + " ") * 13):
        assert som["admin"].post("/api/tjek", json={"text": forkert}).status_code == 422
    assert som["admin"].post("/api/tjek", json={"text": "Majs, " + ("x" * 94 + " ") * 8}).status_code == 200
    assert tjek("majs,vand,salt,olie,krydderier,løgpulver," * 8 + "mælk")["maelkeprotein"][0] == "contains", "uden mellemrum"
    with SessionLocal() as db:
        assert db.get(Product, EAN) is None


def test_en_ny_regel_gaelder_et_gammelt_billede(som, monkeypatch):
    """Kun tegnene gemmes, aldrig hvad reglerne sagde om dem."""
    i = _send(som["admin"])
    assert "contains" not in next(m._billedmappe() / f for f in _filer() if f.endswith(".laest.json")).read_text()
    set_ = []
    monkeypatch.setattr(m, "_tjek_laesning", lambda r, valg: set_.append(r["text"]) or r)
    _laes(som["admin"], i)
    assert "skummetmælk" in set_[0]


def test_en_anden_laeser_laeser_igen(som, monkeypatch):
    i = _send(som["admin"])
    monkeypatch.setattr(k, "LAESER", "en-nyere")
    _laes(som["admin"], i)
    _laes(som["admin"], i)
    assert len(som["laest"]) == 2


def test_fingeraftrykket_foelger_laeseren():
    """Ændres ocr_service/, skal gamle læsninger ikke bruges igen."""
    nu = hashlib.sha256((ROD / "ocr_service/main.py").read_bytes()
                        + (ROD / "ocr_service/requirements.txt").read_bytes()).hexdigest()[:12]
    assert k.LAESER == nu, f'ret LAESER i app/ocr_klient.py til "{nu}"'


def test_spoerges_der_midt_i_laesningen_ventes_der_paa_den(tmp_path, monkeypatch):
    foto, kald = tmp_path / "a.jpg", []
    foto.write_bytes(b"x")

    def langsom(data):
        kald.append(1)
        time.sleep(.2)
        return {"ok": True, "text": "mel", "confidence": 90, "engine": "rapidocr"}

    monkeypatch.setattr(k, "_fra_tjeneste", langsom)
    traade = [threading.Thread(target=k.laes_foto, args=(foto,)) for _ in range(4)]
    [t.start() for t in traade]
    [t.join() for t in traade]
    assert len(kald) == 1


def test_svarer_laeseren_ikke_gemmes_der_intet(som, monkeypatch):
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: None)
    monkeypatch.setattr(k, "read_declaration", lambda data: {"ok": True, "text": "mel", "confidence": 50})
    i = _send(som["admin"])
    assert _laes(som["admin"], i)["engine"] == "tesseract"
    assert not [f for f in _filer() if f.endswith(".json")], "den svage læsning må ikke blive hængende"


def test_en_laeser_der_haenger_stopper_ikke_appen(som, tmp_path, monkeypatch):
    """Første billede venter på den; derefter får alle reservelæseren straks, og
    ingen af appens fælles tråde står og venter."""
    import httpx

    kald = []

    def haenger(*a, **kw):
        kald.append(1)
        time.sleep(.3)
        raise httpx.ReadTimeout("for langsom")

    monkeypatch.undo()
    monkeypatch.setattr(k, "_nede_til", 0.0)
    monkeypatch.setattr(k.httpx, "post", haenger)
    monkeypatch.setattr(k, "read_declaration", lambda data: {"ok": True, "text": "mel", "confidence": 50})
    foer = threading.active_count()
    fotos = [tmp_path / f"{EAN}_{i}.jpg" for i in range(30)]
    start = time.monotonic()
    for f in fotos:
        f.write_bytes(b"x")
        k.forlaes(f)
    assert time.monotonic() - start < .2 and threading.active_count() <= foer + 1
    assert k.laes_foto(fotos[-1])["engine"] == "tesseract"
    k._koe.join()
    assert len(kald) == 1 and time.monotonic() - start < 2
    assert any("svarede ikke" in s["motor"] for s in k.SENESTE), "det er netop den, der skal kunne findes"
    monkeypatch.setattr(k, "_nede_til", 0.0)


def test_den_der_spoerger_gaar_foran_koeen(som, tmp_path, monkeypatch):
    orden = []

    def laes(data):
        orden.append(data.decode())
        time.sleep(.08)
        return {"ok": True, "text": "mel", "confidence": 90}

    monkeypatch.setattr(k, "_fra_tjeneste", laes)
    fotos = [tmp_path / f"{i}.jpg" for i in range(6)]
    for i, f in enumerate(fotos):
        f.write_bytes(str(i).encode())
    for f in fotos[:5]:
        k.forlaes(f)
    time.sleep(.02)
    k.laes_foto(fotos[5])
    assert orden.index("5") <= 2, orden
    k._koe.join()


def test_et_slettet_billede_skriver_ikke_stregkoden_i_loggen(tmp_path, capsys):
    k.forlaes(tmp_path / f"{EAN}_deklaration_x.jpg")
    k._koe.join()
    ud = capsys.readouterr().out
    assert "forlæsning fejlede" in ud and EAN not in ud


def test_oedelagt_gemt_laesning_laeses_igen(som):
    i = _send(som["admin"])
    f = m._billedmappe() / next(f for f in _filer() if f.endswith(".json"))
    f.write_text("{halv")
    assert _laes(som["admin"], i)["ok"] and len(som["laest"]) == 2


def test_laesningen_slettes_med_billedet(som):
    i = _send(som["admin"])
    assert len(_filer()) == 3
    assert som["admin"].delete(f"/api/products/{EAN}/foto/deklaration/{i}").status_code == 200
    assert _filer() == []


def test_diagnostik_viser_hvor_tiden_blev_af_men_ikke_hvilken_vare(som):
    _send(som["admin"])
    assert len(k.SENESTE) == 1 and k.SENESTE[0]["motor"] == "rapidocr"
    assert EAN not in str(k.SENESTE)
    assert som["contributor"].get("/api/diagnostik").status_code == 403


# --- ny vare, eller har vi den? ------------------------------------------

def _hos_jer(c):
    return c.get(f"/api/scan/{EAN}?allergens=maelkeprotein").json().get("hos_jer")


def test_ny_vare_foto_og_bekraeftet(som):
    with SessionLocal() as db:
        db.add(Product(ean=EAN, name="X", source="off", ingredients_text="Mel",
                       fetched_at=m.now().replace(tzinfo=None)))
        db.commit()
    a = som["admin"]
    assert _hos_jer(a) == {"tilfoejet": False, "bekraeftet": False}, "et opslag er ikke at tilføje"
    _send(som["contributor"])
    assert _hos_jer(a) == {"tilfoejet": True, "bekraeftet": False}
    a.post(f"/api/products/{EAN}/confirm", json={"verdicts": {"maelkeprotein": "free"}})
    h = _hos_jer(a)
    assert h["bekraeftet"] and h["af"] == "admin" and h["at"].endswith("Z")
    for hvem in ("anonym", "contributor"):
        assert _hos_jer(som[hvem]) == {"tilfoejet": True, "bekraeftet": True}, "hvem og hvornår er familiens"


def test_nyt_billede_af_en_bekraeftet_vare_kommer_paa_listen(som):
    """Dagplejeren sender et nyere billede af en vare, familien har bekræftet.
    Familien får det at vide, og nævner det noget, er varen gul, til de har svaret."""
    import datetime as dt

    from app.models import ProductPhoto, Verdict

    a, sti = som["admin"], f"/api/scan/{EAN}?allergens=maelkeprotein"
    _send(som["contributor"])
    prof = a.get("/api/profiles").json()[0]
    alle = {x["slug"]: "free" for x in prof["allergens"] if x["active"]}
    a.post(f"/api/products/{EAN}/navn", json={"name": "Mel"})
    a.post(f"/api/products/{EAN}/confirm", json={"verdicts": alle, "ingredients_text": "Mel"})

    def koe():
        return {v["ean"]: v for v in a.get("/api/queue").json()}.get(EAN)

    assert koe() is None and a.get(sti).json()["hos_jer"]["nyt_foto"] is False
    with SessionLocal() as db:      # bekræftelsen skete for en time siden
        for v in db.scalars(select(Verdict).where(Verdict.product_ean == EAN)):
            v.decided_at -= dt.timedelta(hours=1)
        for f in db.scalars(select(ProductPhoto).where(ProductPhoto.product_ean == EAN)):
            f.taget_at -= dt.timedelta(hours=2)
        db.commit()
    assert koe() is None
    _send(som["contributor"], "front")
    assert koe() is None, "en ny forside siger intet om indholdet"
    _send(som["contributor"])
    assert koe()["mangler"] == "nyt_foto" and koe()["kan_goeres_nu"]
    d = a.get(sti).json()
    assert d["result"] == "caution" and d["hos_jer"]["nyt_foto"] is True, "billedet nævner mælk, og svaret er ældre (0.74.0)"
    assert "nyt_foto" not in som["contributor"].get(sti).json()["hos_jer"]
    a.post(f"/api/products/{EAN}/confirm", json={"verdicts": alle})
    assert koe() is None and a.get(sti).json()["hos_jer"]["nyt_foto"] is False and a.get(sti).json()["result"] == "safe"


def test_to_foerste_billeder_af_den_samme_nye_vare(som, monkeypatch):
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import Session

    aegte, kald = Session.commit, []

    def sammenstoed(self):
        kald.append(1)
        if len(kald) == 1:
            raise IntegrityError("insert", {}, Exception("duplicate key"))
        return aegte(self)

    monkeypatch.setattr(Session, "commit", sammenstoed)
    _send(som["admin"], "front")
    monkeypatch.setattr(Session, "commit", aegte)
    assert len(som["admin"].get(f"/api/products/{EAN}/fotos").json()["alle"]["front"]) == 1
    assert len([f for f in _filer() if f.endswith(".jpg")]) == 2


def test_volapyk_fra_den_svage_laeser_bliver_aldrig_til_en_tekst(som, monkeypatch):
    """Et sløret glas nutella (0.54.0): læseren fandt intet, reserven gættede på 541 tegn
    med 35 % sikkerhed, og de blev gemt som varens ingredienser."""
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: None)
    monkeypatch.setattr(k, "read_declaration", lambda data: {"ok": True, "text": "vig SS SNE Be", "raw": "vig SS SNE Be", "confidence": 34.8})
    d = _laes(som["admin"], _send(som["admin"]))
    assert d["ok"] is False and "vig" not in str(d)
    monkeypatch.setattr(k, "read_declaration", lambda data: {"ok": True, "text": "hvedemel, mælk", "raw": "hvedemel, mælk", "confidence": 45})
    d = _laes(som["admin"], _send(som["admin"]))
    assert d["ok"] and "maelkeprotein" in {a["slug"] for a in d["allergens"] if a["state"] == "contains"}


def test_et_ulaeseligt_billede_skjuler_ikke_det_gamle_fund(som, monkeypatch):
    """Det gamle billede nævner mælk, det nye er sløret. Uden `aeldre` kunne hun skrive
    listen selv og svare »fri« for mælk uden at få noget at vide."""
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: {"ok": True, "engine": "rapidocr", "confidence": 97, "text": "Ingredienser: hvedemel, sødmælk"})
    assert _laes(som["admin"], _send(som["admin"]))["ok"]
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: None)
    monkeypatch.setattr(k, "read_declaration", lambda data: {"ok": True, "text": "vig SS", "raw": "vig SS", "confidence": 34.8})
    d = _laes(som["admin"], _send(som["admin"]))
    assert d["ok"] is False and "maelkeprotein" in d["aeldre"]["naevner"]


def _i_koen(som):
    return {v["ean"]: v for v in som["admin"].get("/api/queue").json()}.get(EAN)


def test_et_billede_ingen_kan_laese_staar_for_sig_paa_mangler_svar(som, monkeypatch):
    """Et sløret glas nutella (0.54.0) stod under »Kan gøres nu«, selv om intet kunne læses."""
    svar = {"text": "Ingredienser: majs, vand", "confidence": 97.0}
    laest = []
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: laest.append(1) or {"ok": True, "engine": "rapidocr", "linjer": 3, **svar})
    monkeypatch.setattr(k, "read_declaration", lambda data: {"ok": True, "text": "vig SS", "raw": "vig SS", "confidence": 34.8})
    som["admin"].post(f"/api/products/{EAN}/navn", json={"name": "Glas"})
    _send(som["admin"])
    assert _i_koen(som)["kan_goeres_nu"] and _i_koen(som)["billedfejl"] is None

    svar.update(text="", confidence=0.0)
    i = _send(som["admin"])
    v = _i_koen(som)
    assert (v["mangler"], v["billedfejl"], v["kan_goeres_nu"]) == ("nyt_billede", "ulaeseligt", False)
    n = len(laest)
    assert _laes(som["admin"], i)["ok"] is False and _i_koen(som) and len(laest) == n, "et tomt svar huskes også"

    svar.update(text="Kanindedeore JAaf MELK", confidence=76.0)
    _send(som["admin"])
    assert _i_koen(som)["billedfejl"] == "svaert"

    # Svaret »indeholder«: kun det helt ulæselige nævnes, og svaret røres ikke.
    alle = {a["slug"]: "contains" for p in som["admin"].get("/api/profiles").json() for a in p["allergens"] if a["active"]}
    assert som["admin"].post(f"/api/products/{EAN}/confirm", json={"verdicts": alle, "ingredients_text": "Mælk"}).status_code == 200
    assert _i_koen(som) is None
    svar.update(text="", confidence=0.0)
    _send(som["admin"])
    assert _i_koen(som)["mangler"] == "nyt_billede"
    assert som["admin"].get(f"/api/scan/{EAN}?allergens=maelkeprotein").json()["result"] == "unsafe"
    assert som["admin"].post(f"/api/queue/{EAN}/fjern").status_code == 200 and _i_koen(som) is None


def test_et_ulaest_billede_holdes_ikke_for_daarligt(som, monkeypatch):
    """Læseren er nede: så ved ingen noget om billedet, og varen bliver, hvor den er."""
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: None)
    som["admin"].post(f"/api/products/{EAN}/navn", json={"name": "Glas"})
    _send(som["admin"])
    assert _i_koen(som)["kan_goeres_nu"] is True
