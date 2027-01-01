"""En ny allergi, og varerne er de samme (0.64.0). Er der den mindste tvivl, må varen ikke være med."""
import datetime as dt
import json

import pytest
from sqlalchemy import delete, select, update

import app.main as m
from app import ocr_klient
from app.db import SessionLocal, default_household
from app.models import Person, Product, ProductPhoto, ProfileAllergen, Svarlog, Verdict

from test_gentjek import EAN, NY, _bed, som  # noqa: F401
from test_personer import M, _ny, _vaelg, hus  # noqa: F401

K, AE = "kiwi", "aeg"
TEKST = "Hvedemel, vand, rapsolie, salt"
LISTE = "Ingredienser: " + TEKST


def _ret(ean=EAN, **felter):
    with SessionLocal() as db:
        p = db.get(Product, ean)
        for n, v in felter.items():
            setattr(p, n, v)
        if "ingredients_text" in felter:
            p.ingredients_hash = m.ingredients_hash(p.ingredients_text)
        db.commit()


def _slaa(c, slug, til=True):
    p = c.get("/api/profiles").json()[0]["id"]
    assert c.post(f"/api/profiles/{p}/allergens", json={"slug": slug, "active": til}).status_code == 200


def _svar(c, ean=EAN, **v):
    assert c.post(f"/api/products/{ean}/confirm", json={"verdicts": v}).status_code == 200


def _nye(c):
    r = c.get("/api/nye-allergier")
    assert r.status_code == 200, r.text
    return {v["ean"]: v for v in r.json()["varer"]}


def _farve(c, ean=EAN):
    t = c.get("/api/personer").json()
    return c.get(f"/api/scan/{ean}", params={"allergens": ",".join(t["slugs"]), "spor": ",".join(f"{a}:{b}" for a, b in t["spor"].items())}).json()["result"]


@pytest.fixture
def klar(hus):  # noqa: F811
    """Begge varer er svaret fri for mælk, og SÅ bliver kiwi slået til."""
    def ryd():
        with SessionLocal() as db:
            db.execute(delete(ProductPhoto).where(ProductPhoto.product_ean.in_((EAN, NY))))
            db.execute(delete(Svarlog).where(Svarlog.product_ean.in_((EAN, NY))))
            db.execute(update(ProfileAllergen).values(til_at=None))      # aldrig slået til før
            db.commit()
    ryd()
    for e in (EAN, NY):
        _ret(e, ingredients_text=TEKST, navn_manuelt="Knækbrød", off_liste=None, off_allergen_tags=[], off_trace_tags=[])
        _svar(hus["mor"], e, **{M: "free"})
    yield hus
    ryd()


def test_et_ja_til_dem_alle(klar):
    c = klar["mor"]
    assert _nye(c) == {}                                   # intet er slået til siden
    _slaa(c, K)
    assert _farve(c) != "safe"
    d = _nye(c)
    assert set(d) == {EAN, NY} and d[EAN]["mangler"] == ["Kiwi"] and d[EAN]["tekst"] == TEKST
    assert _farve(c) != "safe", "at se listen er ikke et svar"
    r = c.post("/api/nye-allergier", json={"varer": {EAN: d[EAN]["aftryk"]}}).json()
    assert (r["gemt"], r["sprunget"]) == (1, 0)
    assert _farve(c) == "safe" and _farve(c, NY) != "safe", "kun den, hun sagde ja til"
    assert set(_nye(c)) == {NY}
    h = c.get(f"/api/products/{EAN}/historik").json()["historik"][0]
    assert (h["af"], h["tekst"], h["aendringer"]) == ("mor", "samlet", [{"navn": "Kiwi", "foer": None, "efter": "free"}])


@pytest.mark.parametrize("felter", [
    {"ingredients_text": "Hvedemel, vand, kiwi, salt"}, {"ingredients_text": "Hvedemel, vand, tropisk frugt"},
    {"ingredients_text": "Hvedemel, vand. Kan indeholde spor af kiwi"}, {"ingredients_text": ""}, {"ingredients_text": "Mel"},
])
def test_teksten_giver_tvivl(klar, felter):
    _ret(**felter)
    _svar(klar["mor"], **{M: "free"})                      # svaret passer til teksten; det er kun kiwi, der er i tvivl
    _slaa(klar["mor"], K)
    assert set(_nye(klar["mor"])) == {NY}


@pytest.mark.parametrize("felter", [
    {"navn_manuelt": "Smoothie med kiwi"}, {"brand": "Kiwi & co"}, {"navn_manuelt": None, "name": None},
    {"off_liste": "Hvedemel, kiwi, salt"}, {"ingredients_text": TEKST + ", sukker"},
])
def test_resten_af_det_appen_ved_giver_tvivl(klar, felter):
    _slaa(klar["mor"], K)
    _ret(**felter)
    assert set(_nye(klar["mor"])) == {NY}
    _ret(brand=None, name="Knækbrød")


def test_det_der_blev_ladt_aabent_med_vilje_er_ikke_med(klar):
    """Æg var på listen, da hun svarede, og hun lod det stå."""
    _slaa(klar["mor"], AE)
    _svar(klar["mor"], **{M: "free"})
    _slaa(klar["mor"], K)
    assert set(_nye(klar["mor"])) == {NY}


def test_slaaet_til_foer_svaret_eller_fra_igen(klar):
    _slaa(klar["mor"], K)
    _svar(klar["mor"], **{M: "free"})                      # set på efter kiwi kom på: hun lod den stå
    assert set(_nye(klar["mor"])) == {NY}
    _slaa(klar["mor"], K, False)
    assert _nye(klar["mor"]) == {}


def test_uenighed_og_manglende_forside(klar, monkeypatch):
    _slaa(klar["mor"], K)
    _bed(klar["dagplejer"])
    assert set(_nye(klar["mor"])) == {NY}
    monkeypatch.setattr(m, "KRAEV_FORSIDE", True)
    assert _nye(klar["mor"]) == {}


@pytest.mark.parametrize("laest, senere, med", [
    ({"text": LISTE, "confidence": 95}, False, True), ({"text": LISTE + ", kiwi", "confidence": 95}, False, False),
    ({"text": LISTE, "mere": "spor af kiwi", "confidence": 95}, False, False), ({"text": "", "confidence": 0}, False, False),
    (None, False, False), ({"text": LISTE, "confidence": 95}, True, False),
    # Der er en linje, læseren ikke kunne læse: den kan være den, der nævner kiwi.
    ({"text": LISTE, "confidence": 95, "huller": [1]}, False, False),
    # Læst, men ikke så nogen kan stole på det: så er »intet nævnt« ikke noget værd.
    ({"text": LISTE, "confidence": 70}, False, False), ({"text": "Bedst før 12.12, opbevares tørt", "confidence": 97}, False, False),
])
def test_billederne_er_ogsaa_laest(klar, monkeypatch, laest, senere, med):
    monkeypatch.setattr(ocr_klient, "forlaes", lambda *a, **k: None)
    fil = "ny-allergi-prøve.jpg"
    foto = m._billedmappe() / fil
    foto.write_bytes(b"x")
    if laest is not None:
        ocr_klient.laest_fil(foto).write_text(json.dumps({"laeser": ocr_klient.LAESER, "svar": laest}), encoding="utf-8")
    try:
        with SessionLocal() as db:
            db.add(ProductPhoto(household_id=default_household(db).id, product_ean=EAN, slags="deklaration", fil=fil,
                                taget_at=dt.datetime(2030, 1, 1) if senere else dt.datetime(2020, 1, 1)))
            db.commit()
        _slaa(klar["mor"], K)
        assert (EAN in _nye(klar["mor"])) is med
    finally:
        foto.unlink()
        ocr_klient.laest_fil(foto).unlink(missing_ok=True)


def test_aendret_mellem_listen_og_ja(klar):
    _slaa(klar["mor"], K)
    d = _nye(klar["mor"])
    _ret(NY, ingredients_text="Hvedemel, kiwi")
    r = klar["mor"].post("/api/nye-allergier", json={"varer": {e: v["aftryk"] for e, v in d.items()} | {"5709999999999": "x"}}).json()
    assert (r["gemt"], r["sprunget"]) == (1, 2)
    assert _farve(klar["mor"]) == "safe" and _farve(klar["mor"], NY) != "safe"


def test_rolle_og_login(klar):
    for c, kode in ((klar["dagplejer"], 403), (klar["anonym"], 401)):
        assert c.get("/api/nye-allergier").status_code == kode
        assert c.post("/api/nye-allergier", json={"varer": {EAN: "x"}}).status_code == kode


def test_en_ny_person_faar_ogsaa_hjaelp(klar):
    b = _ny(klar["mor"], "B", {AE: "strict"})
    assert _nye(klar["mor"]) == {}
    _vaelg(klar["mor"], 0, b)
    d = _nye(klar["mor"])
    assert set(d) == {EAN, NY} and d[EAN]["mangler"] == [m.RULES.allergens[AE]["meta"]["name_da"]]
    # Rettes B's liste, er kun det nye nyt.
    assert klar["mor"].put(f"/api/personer/{b}", json={"navn": "B", "allergener": {AE: "strict", K: "strict"}, "delt": True}).status_code == 200
    with SessionLocal() as db:
        til = db.scalar(select(Person.til).where(Person.id == b))
    assert set(til) == {AE, K} and til[AE] < til[K]
    r = klar["mor"].post("/api/nye-allergier", json={"varer": {e: v["aftryk"] for e, v in _nye(klar["mor"]).items()}}).json()
    assert r["gemt"] == 2 and _farve(klar["mor"]) == "safe"
    with SessionLocal() as db:
        assert {v.basis for v in db.scalars(select(Verdict).where(Verdict.product_ean == EAN))} == {"manual"}


@pytest.mark.parametrize("laest, med", [(None, False), ({"text": "Knækbrød", "confidence": 95}, True), ({"text": "Kiwi crackers", "confidence": 95}, False)])
def test_en_forside_der_ikke_er_laest_er_ikke_det_samme_som_intet_nævnt(klar, monkeypatch, laest, med):
    monkeypatch.setattr(ocr_klient, "forlaes", lambda *a, **k: None)
    foto = m._billedmappe() / "ny-allergi-forside.jpg"
    foto.write_bytes(b"x")
    if laest is not None:
        ocr_klient.laest_fil(foto).write_text(json.dumps({"laeser": ocr_klient.LAESER, "svar": laest}), encoding="utf-8")
    try:
        with SessionLocal() as db:
            db.add(ProductPhoto(household_id=default_household(db).id, product_ean=EAN, slags="front", fil=foto.name, taget_at=dt.datetime(2020, 1, 1)))
            db.commit()
        _slaa(klar["mor"], K)
        assert (EAN in _nye(klar["mor"])) is med
    finally:
        foto.unlink()
        ocr_klient.laest_fil(foto).unlink(missing_ok=True)


@pytest.mark.parametrize("felter", [{"off_allergen_tags": ["en:kiwi"]}, {"off_trace_tags": ["en:kiwi"]}])
def test_open_food_facts_eget_maerke_taeller_ogsaa_uden_en_regel(klar, felter):
    _slaa(klar["mor"], K)
    _ret(**felter)
    assert set(_nye(klar["mor"])) == {NY}


@pytest.mark.parametrize("ord_", ["klwi", "KIWl", "kivi", "k1wi", "KIVVI", "tropiske frugter", "exotische Früchte"])
def test_fejllaest_eller_fremmed_kiwi_er_tvivl(klar, ord_):
    _ret(ingredients_text=TEKST + ", " + ord_)
    _svar(klar["mor"], **{M: "free"})
    _slaa(klar["mor"], K)
    assert set(_nye(klar["mor"])) == {NY}


def test_slukket_og_taendt_igen_er_ikke_et_nyt_spoergsmaal(klar):
    """Æg stod på listen, og hun lod det stå. Et fejltryk må ikke få det til at ligne en ny allergi."""
    _slaa(klar["mor"], AE)
    _svar(klar["mor"], **{M: "free"})
    _slaa(klar["mor"], AE, False)
    _slaa(klar["mor"], AE)
    assert set(_nye(klar["mor"])) == {NY}


def test_et_svar_der_er_taget_tilbage_kommer_ikke_igen(klar):
    _slaa(klar["mor"], K)
    klar["mor"].post("/api/nye-allergier", json={"varer": {EAN: _nye(klar["mor"])[EAN]["aftryk"]}})
    assert klar["mor"].post(f"/api/products/{EAN}/confirm", json={"verdicts": {}, "fortryd": [K]}).status_code == 200
    assert set(_nye(klar["mor"])) == {NY}


def test_stod_det_paa_en_andens_liste_er_det_ikke_nyt(klar):
    b = _ny(klar["mor"], "B", {AE: "strict"})
    _svar(klar["mor"], **{M: "free"})                      # svaret, efter der blev spurgt til æg
    with SessionLocal() as db:
        db.get(Person, b).til = None                       # fra 0.63.0: intet tidspunkt
        db.commit()
    _slaa(klar["mor"], AE)
    assert _nye(klar["mor"]) == {}


@pytest.mark.parametrize("tekst, hele, mere, kun", [
    ("Svinekød, salt, starterkultur", "", "", True),
    ("Svinekød, salt", "Svinekød, salt. Med yoghurtkultur", "", True),
    ("Svinekød, salt", "", "Svinekød, salt, starterkultur", True),
    ("Svinekød, salt", "", "", False),                                          # intet fundet: der er intet at være enig i
    ("Svinekød, salt, starterkultur, mælk", "", "", False),
    ("Svinekød, starterkultur. Kan indeholde spor af mælk", "", "", False),
    ("Svinekød, starterkultur", "Svinekød, starterkultur. Nyd den med mælk", "", False),
    ("Svinekød, starterkultur", "", "Svinekød, starterkultur, mælk", False),
    ("Svinekød, starterkultur", "", "Svinekød, starterkultur. Kan indeholde spor af mælk", False),
    ("Svinekød, salt", "Svinekød, salt. Med yoghurtkultur", "Svinekød, salt, mælk", False),
    # Sporsætningen blev klippet fra, og kulturen står begge steder
    ("Svinekød, starterkultur", "Ingredienser: Svinekød, starterkultur. Kan indeholde spor af mælk", "", False),
])
@pytest.mark.parametrize("valg", ["strict", "spor_nej"])
def test_kun_en_ingrediens_der_kan_skjule_det(tekst, hele, mere, kun, valg):
    """Kun da bliver et svar, der er nyere end billedet, stående, når billedet læses igen."""
    a = next(a for a in m._tjek_tekst(tekst, hele, {M: valg}, mere) if a["slug"] == M)
    assert a["kun_maaske"] is kun, a


def test_hvert_svar_har_sin_egen_tid_og_kun_for_familien(klar):
    c = klar["mor"]
    foer = c.get(f"/api/scan/{EAN}").json()["hos_jer"]["svaret"][M]
    with SessionLocal() as db:
        for v in db.scalars(select(Verdict).where(Verdict.product_ean == EAN)):
            v.decided_at -= dt.timedelta(days=2)
        db.commit()
    _slaa(c, K)
    _svar(c, **{K: "free"})
    h = c.get(f"/api/scan/{EAN}").json()["hos_jer"]
    assert h["svaret"][M] < foer <= h["svaret"][K] == h["at"], "mælk er ikke svaret igen, fordi kiwi er"
    from fastapi.testclient import TestClient
    assert "svaret" not in TestClient(m.app).get(f"/api/scan/{EAN}").json()["hos_jer"]


def test_et_billede_der_kom_mens_hun_svarede_er_ikke_set(klar):
    """Ellers hed det »svaret efter billedet«, og hverken listen eller panelet spurgte om det."""
    c = klar["mor"]
    with SessionLocal() as db:
        f = ProductPhoto(household_id=1, product_ean=EAN, slags="deklaration", fil="nyt.jpg", bredde=9, hoejde=9, taget_af="h",
                         taget_at=m.now().replace(tzinfo=None) - dt.timedelta(minutes=5))
        db.add(f)
        db.commit()
        nr = f.id
    svar = lambda foto: c.post(f"/api/products/{EAN}/confirm", json={"verdicts": {M: "free"}, "foto": foto}).status_code  # noqa: E731
    h = lambda: (lambda d: (d["hos_jer"]["nyt_foto"], d["hos_jer"]["svaret"][M] > d["fotos"]["deklaration"]["taget_at"]))(c.get(f"/api/scan/{EAN}").json())  # noqa: E731
    assert svar(nr - 1) == 200 and h() == (True, False)
    assert EAN in {v["ean"] for v in c.get("/api/queue").json()}
    with SessionLocal() as db:
        db.get(ProductPhoto, nr).taget_at -= dt.timedelta(minutes=5)
        db.commit()
    assert svar(nr) == 200 and h() == (False, True), "set: så er det svaret"
    with SessionLocal() as db:
        db.delete(db.get(ProductPhoto, nr))
        db.commit()


def test_et_svar_i_flok_er_ikke_set_paa_billedet(klar):
    c = klar["mor"]
    _slaa(c, K)
    fund = {v["ean"]: v["aftryk"] for v in c.get("/api/nye-allergier").json()["varer"]}
    assert c.post("/api/nye-allergier", json={"varer": fund}).json()["gemt"] == len(fund) >= 1
    h = c.get(f"/api/scan/{EAN}").json()["hos_jer"]
    assert M in h["svaret"] and K not in h["svaret"]


def test_et_aeldre_billede_der_blev_sendt_senere_er_ikke_nyt(klar):
    """Det lå på en telefon uden signal. Det må hverken blive det nyeste eller lægge varen på listen igen."""
    c, nu = klar["mor"], m.now().replace(tzinfo=None)
    with SessionLocal() as db:
        nyt, gammelt = (ProductPhoto(household_id=1, product_ean=EAN, slags="deklaration", fil=fil, bredde=9, hoejde=9, taget_af="h",
                                     taget_at=nu - dt.timedelta(minutes=siden)) for fil, siden in (("nyt.jpg", 5), ("gammelt.jpg", 30)))
        db.add(nyt)
        db.flush()
        db.add(gammelt)
        db.commit()
        a, b = nyt.id, gammelt.id
    f = lambda: c.get(f"/api/scan/{EAN}").json()["fotos"]["deklaration"]  # noqa: E731
    assert b > a and (f()["id"], f()["nr"]) == (a, b)
    # Det var der, da varen blev åbnet
    assert c.post(f"/api/products/{EAN}/confirm", json={"verdicts": {M: "free"}, "foto": f()["nr"]}).status_code == 200
    d = c.get(f"/api/scan/{EAN}").json()
    assert d["fotos"]["deklaration"]["id"] == a and d["hos_jer"]["nyt_foto"] is False
    # Men kom det, mens panelet stod åbent, har ingen set det: det kan være den anden halvdel af listen
    assert c.post(f"/api/products/{EAN}/confirm", json={"verdicts": {M: "free"}, "foto": a}).status_code == 200
    d = c.get(f"/api/scan/{EAN}").json()
    assert d["fotos"]["deklaration"]["id"] == b and d["hos_jer"]["nyt_foto"] is True
    assert EAN in {v["ean"] for v in c.get("/api/queue").json()}


def test_et_spormaerke_uden_en_liste_siges(hus):  # noqa: F811
    """Motoren ser kun på mærker, når der er en tekst. Uden `maerket` stod der bare »ved det ikke«."""
    _ret(ingredients_text=None, off_trace_tags=["en:milk"])
    a = hus["mor"].get(f"/api/scan/{EAN}", params={"allergens": M, "spor": f"{M}:strict"}).json()["allergens"][0]
    assert a["state"] == "unknown" and a["maerket"] is True
