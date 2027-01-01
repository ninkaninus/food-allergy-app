"""Frugt og grønt uden stregkode (0.44.0). Navnet er hele varen."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

import app.main as m
from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.frugt import EGNE_FRA, FOELGES, NAVNE
from app.models import Product, ProductIngredient, ProductPhoto, Profile, ReviewItem, User, Varsel, Verdict

PW, SAET = "korrekt-hest-batteri-haefteklamme", ("banan", "tomat", "fersken")


@pytest.fixture
def som(monkeypatch):
    init_db()
    monkeypatch.setattr(m, "KRAEV_FORSIDE", True)

    async def aldrig(*a, **k):
        pytest.fail("en vare uden stregkode må aldrig slås op på nettet")

    monkeypatch.setattr(m.off, "fetch_product", aldrig)
    ud = {"anonym": TestClient(m.app)}
    with SessionLocal() as db:
        hh = default_household(db).id
        for navn, rolle in (("mor", "admin"), ("dagplejer", "contributor")):
            if db.scalar(select(User).where(User.email == f"loes-{navn}@example.dk")) is None:
                db.add(User(household_id=hh, email=f"loes-{navn}@example.dk", name=navn, password_hash=hash_password(PW), role=rolle))
        db.commit()
        profil = db.scalar(select(Profile.id).where(Profile.household_id == hh))
    for navn in ("mor", "dagplejer"):
        ud[navn] = TestClient(m.app)
        assert ud[navn].post("/api/auth/login", json={"email": f"loes-{navn}@example.dk", "password": PW}).status_code == 200
    foer = {a["slug"]: a["active"] for a in ud["mor"].get("/api/profiles").json()[0]["allergens"]}

    def saet(valgte):
        for s in foer:
            ud["mor"].post(f"/api/profiles/{profil}/allergens", json={"slug": s, "active": s in valgte, "severity": "strict"})

    saet(SAET)
    yield ud
    saet({s for s, til in foer.items() if til})
    with SessionLocal() as db:
        for model in (Verdict, ReviewItem, ProductIngredient, ProductPhoto, Varsel):
            db.execute(delete(model).where(model.product_ean.like("99999%")))
        db.execute(delete(Product).where(Product.ean.like("99999%")))
        db.commit()


def _ny(c, navn):
    r = c.post("/api/loese", json={"name": navn})
    assert r.status_code == 200, r.text
    return r.json()["ean"]


def _dom(c, ean, allergens=SAET):
    return c.get(f"/api/scan/{ean}?allergens={','.join(allergens)}").json()


def _fri(c, ean, **mere):
    return c.post(f"/api/products/{ean}/confirm", json={"verdicts": {s: "free" for s in SAET}, **mere})


def _koe(c):
    return {v["ean"]: v for v in c.get("/api/queue").json()}


@pytest.mark.parametrize("navn", ["Banan", "bananer", "Cherrytomater", "Nektarin", "Ferskner"])
def test_det_der_staar_paa_allergilisten_er_roedt_uden_at_nogen_svarer(som, navn):
    ean = _ny(som["mor"], navn)
    for c in som.values():
        assert _dom(c, ean)["result"] == "unsafe"
    assert ean not in _koe(som["mor"]), "rød er et svar"


def test_en_mango_skal_et_menneske_svare_paa(som):
    ean = _ny(som["mor"], "  Mango ")
    d = _dom(som["mor"], ean)
    assert d["result"] == "unverified" and d["loes"] is True and d["product"]["name"] == "Mango"
    assert _koe(som["mor"])[ean]["kan_goeres_nu"] is True, "der er ingen pakke at vente på"
    assert _fri(som["mor"], ean).status_code == 200, "uden et billede af en forside"
    assert _dom(som["dagplejer"], ean)["result"] == "safe" and ean not in _koe(som["mor"])
    fundet = som["anonym"].get("/api/soeg?q=mango&status=safe&allergens=" + ",".join(SAET)).json()["varer"]
    assert [(v["navn"], v["loes"], v["gruppe"]) for v in fundet if v["ean"] == ean] == [("Mango", True, "Frugt og grønt")]


@pytest.mark.parametrize("navn", ["Frugtsalat", "Smoothie", "Blandet salat"])
def test_en_blanding_foreslaas_aldrig_som_fri(som, navn):
    ean = _ny(som["mor"], navn)
    assert _dom(som["mor"], ean)["result"] == "caution"


def test_den_samme_findes_kun_en_gang(som):
    a = som["mor"].post("/api/loese", json={"name": "Mango"}).json()
    b = som["dagplejer"].post("/api/loese", json={"name": "  mAnGo  "}).json()
    assert a["ny"] is True and b == {"ean": a["ean"], "ny": False}
    assert _ny(som["mor"], "Kiwi") != a["ean"]


def test_et_nyt_navn_er_en_ny_frugt(som):
    ean = _ny(som["mor"], "Mango")
    _fri(som["mor"], ean)
    som["mor"].post(f"/api/products/{ean}/navn", json={"name": "mango"})
    assert _dom(som["mor"], ean)["result"] == "safe", "kun et stort bogstav"
    som["mor"].post(f"/api/products/{ean}/navn", json={"name": "Kiwi"})
    assert _dom(som["mor"], ean)["result"] == "unverified", "svaret var om en mango"
    som["mor"].post(f"/api/products/{ean}/navn", json={"name": "Banan"})
    assert _dom(som["mor"], ean)["result"] == "unsafe"


def test_teksten_kan_ikke_sige_noget_andet_end_navnet(som):
    ean = _ny(som["mor"], "Mango")
    _fri(som["mor"], ean, ingredients_text="noget helt andet")
    assert _dom(som["mor"], ean)["product"]["ingredients_text"] == "Mango"


def test_en_ny_allergi_goer_den_roed(som):
    ean = _ny(som["mor"], "Avocado")
    _fri(som["mor"], ean)
    assert _dom(som["mor"], ean)["result"] == "safe"
    assert _dom(som["mor"], ean, [*SAET, "avocado"])["result"] == "unsafe"


def test_dagplejeren_spoerger_og_familien_faar_besked(som):
    ean = _ny(som["dagplejer"], "Papaja")
    with SessionLocal() as db:
        assert db.scalar(select(Varsel).where(Varsel.product_ean == ean)) is not None
    assert ean in _koe(som["mor"])
    assert _fri(som["dagplejer"], ean).status_code == 403


def test_kun_med_login_og_kun_et_rigtigt_navn(som):
    assert som["anonym"].post("/api/loese", json={"name": "Mango"}).status_code == 401
    for navn in ("", "   ", "1", "12345", "!!", "a"):
        assert som["mor"].post("/api/loese", json={"name": navn}).status_code in (400, 422), navn
    assert som["mor"].post("/api/loese", json={"name": "x" * 61}).status_code == 422


def test_et_nummer_ingen_har_oprettet(som):
    ean = "99999123456789"
    assert _dom(som["anonym"], ean)["found"] is False
    assert _fri(som["mor"], ean).status_code == 404
    assert som["mor"].post(f"/api/products/{ean}/navn", json={"name": "Mango"}).status_code == 404


def test_ingen_butikskode_ligner_en_af_appens_egne():
    for ean in ("5701234567890", "9999912345678", "99999123", "09999912345678", "999991234567890"):
        assert not m._er_loes(ean), ean
    assert m._er_loes("99999000000001")


def test_en_pakke_kraever_stadig_forsiden(som):
    assert som["mor"].post("/api/products/5700000000888/confirm", json={"verdicts": {"banan": "free"}, "ingredients_text": "Majs"}).status_code == 409


# --- alle gængse slags, lagt i fra start -------------------------------------

@pytest.fixture
def frugt(som, monkeypatch):
    monkeypatch.setenv("SAA_FRUGT", "1")
    init_db()
    return som


def _alle():
    with SessionLocal() as db:
        return {p.navn_manuelt: p.ean for p in db.scalars(select(Product).where(Product.ean.like("99999%")))}


def test_alle_gaengse_ligger_der_og_ingen_er_svaret(frugt):
    alle = _alle()
    assert len(alle) == len(NAVNE) == len(set(NAVNE)) > 120 and alle["Æbler"] == "99999000000001"
    varer = frugt["anonym"].get("/api/soeg?limit=200&allergens=" + ",".join(SAET)).json()["varer"]
    dom = {v["navn"]: v["status"] for v in varer if v["loes"]}
    assert "safe" not in dom.values()
    assert {n for n, s in dom.items() if s == "unsafe"} == {"Bananer", "Ferskner", "Nektariner", "Tomater", "Cherrytomater"}


def test_de_staar_paa_listen_som_andre_varer(som, monkeypatch):
    c = som["mor"]
    c.post("/api/products/5700000000895/navn", json={"name": "Majs"})
    monkeypatch.setenv("SAA_FRUGT", "1")
    antal = som["anonym"].get("/api/attribution").json()["varer"]
    init_db()
    liste, alle = c.get("/api/queue").json(), _alle()
    loese = [v for v in liste if v["loes"]]
    roede = {"Bananer", "Ferskner", "Nektariner", "Tomater", "Cherrytomater"}
    assert {v["name"] for v in loese} == set(NAVNE) - roede, "alle dem, der ikke er røde af sig selv"
    assert all(v["kan_goeres_nu"] and v["tilfoejet"] for v in loese)
    assert [v["loes"] for v in liste] == sorted(v["loes"] for v in liste), "en vare, nogen har scannet, står først"
    assert som["anonym"].get("/api/attribution").json()["varer"] == antal, "de tæller først som jeres, når de er svaret"
    _fri(c, alle["Porrer"])
    assert alle["Porrer"] not in _koe(c) and len(_koe(c)) == len(liste) - 1
    c.post(f"/api/queue/{alle['Okra']}/fjern")
    assert alle["Okra"] not in _koe(c)
    c.delete("/api/products/5700000000895")


def test_der_kommer_ingen_besked_om_dem_foer_nogen_spoerger(frugt):
    with SessionLocal() as db:
        db.execute(delete(Varsel))
        db.commit()
    frugt["mor"].get("/api/queue")
    with SessionLocal() as db:
        assert not db.scalars(select(Varsel)).all()


def test_en_slettet_kommer_ikke_igen_men_en_ny_goer(frugt, monkeypatch):
    import app.db as d
    frugt["mor"].delete(f"/api/products/{_alle()['Okra']}")
    init_db()
    assert "Okra" not in _alle()
    monkeypatch.setattr(d, "NAVNE", (*NAVNE, "Yuzu"))
    init_db()
    alle = _alle()
    assert alle["Yuzu"] == f"99999{len(NAVNE) + 1:09d}" and "Okra" not in alle
    assert int(_ny(frugt["mor"], "Pitahaya")[5:]) > EGNE_FRA, "familiens egne har deres egne numre"


@pytest.mark.parametrize("q, navn", [("kartoffel", "Kartofler"), ("gulerod", "Gulerødder"), ("fersken", "Ferskner"),
                                     ("banan", "Bananer"), ("æble", "Æbler"), ("avokado", "Avocado"), ("majs", "Majskolber")])
def test_ental_finder_flertal(frugt, q, navn):
    assert navn in [v["navn"] for v in frugt["anonym"].get("/api/soeg", params={"q": q, "allergens": "aeg", "limit": 200}).json()["varer"]]






def test_dagplejeren_kan_spoerge_om_en_der_ligger_der(frugt):
    ean = _ny(frugt["dagplejer"], "porrer")
    foerst = next(e for e, v in _koe(frugt["mor"]).items() if v["loes"])
    assert ean == _alle()["Porrer"] and foerst == ean, "den, nogen spørger om, står over resten af frugten"
    _ny(frugt["dagplejer"], "Bananer")
    assert _alle()["Bananer"] not in _koe(frugt["mor"]), "den er rød; der er intet at spørge om"


def test_reglerne_kender_hvert_navn_rigtigt():
    """En ny frugt på listen må ikke blive rød for noget, den ikke er."""
    fund = {(n, s) for n in NAVNE for s in m.RULES.allergens for ocr in (False, True)
            if m.RULES.evaluate(s, n, ocr=ocr).state.value != "unknown"}
    assert fund == {("Bananer", "banan"), ("Ferskner", "fersken"), ("Nektariner", "fersken"), ("Abrikoser", "abrikos"),
                    ("Jordbær", "jordbaer"), ("Hindbær", "hindbaer"), ("Brombær", "brombaer"), ("Avocado", "avocado"), ("Tomater", "tomat"),
                    ("Cherrytomater", "tomat"), ("Kiwi", "kiwi"), ("Knoldselleri", "selleri"), ("Bladselleri", "selleri"), ("Edamamebønner", "soja")}
    assert not {n for v in FOELGES.values() for n in v} - set(NAVNE) and set(FOELGES) <= set(m.RULES.allergens)


@pytest.mark.parametrize("navn", ["Snacktomater", "Babybananer", "Madbananer", "Bøftomat", "Bannan", "Donutfersken", "Fersgen", "Bannaner", "Ba-nan"])
def test_et_sammensat_eller_stavet_forkert_navn_foreslaas_aldrig_som_fri(frugt, navn):
    """Reglerne ser kun et ord, hvor det begynder, så de lignede noget, der var i orden."""
    c, ean = frugt["dagplejer"], _ny(frugt["dagplejer"], navn)
    assert _dom(c, ean)["result"] in ("caution", "unsafe")
    assert ean in _koe(frugt["mor"]) or _dom(c, ean)["result"] == "unsafe"


def test_ingen_af_de_gaengse_bliver_gule_af_det(frugt):
    varer = frugt["anonym"].get("/api/soeg?limit=200&allergens=" + ",".join(m.RULES.allergens)).json()["varer"]
    assert not [v["navn"] for v in varer if v["loes"] and v["status"] == "caution"]


def test_et_svar_lander_ikke_paa_en_anden_frugt(frugt):
    """Den anden forælder omdøbte den, efter at skærmen blev vist."""
    c, ean = frugt["mor"], _ny(frugt["mor"], "Mango rød")
    c.post(f"/api/products/{ean}/navn", json={"name": "Snackpeber"})
    assert _fri(c, ean, navn="Mango rød").status_code == 409
    assert _dom(c, ean)["result"] == "unverified"


def test_omdoebt_i_en_aeldre_udgave(som):
    """0.43.2 skiftede navnet, men ikke teksten eller svarene."""
    ean = _ny(som["mor"], "Mango")
    _fri(som["mor"], ean)
    with SessionLocal() as db:
        db.get(Product, ean).navn_manuelt = "Banan"
        db.commit()
    init_db()
    assert _dom(som["mor"], ean)["result"] == "unsafe" and _dom(som["mor"], ean)["product"]["ingredients_text"] == "Banan"


def test_et_billede_kan_ikke_opfinde_et_nummer(frugt):
    import io
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(b, "JPEG")
    for ean in ("99999000000300", "99999999999999"):
        r = frugt["dagplejer"].post(f"/api/products/{ean}/foto?slags=front", files={"image": ("x.jpg", b.getvalue(), "image/jpeg")})
        assert r.status_code == 404
    ean = _alle()["Porrer"]
    assert frugt["dagplejer"].post(f"/api/products/{ean}/foto?slags=front", files={"image": ("x.jpg", b.getvalue(), "image/jpeg")}).status_code == 200


@pytest.mark.parametrize("navn, ventet", [("Blomme", ["Fersken"]), ("Sveskeblommer", ["Fersken"]), ("Gul kiwi", ["Banan"]), ("Pære", ["Fersken"]), ("Agurk", []), ("Moreller", ["Fersken"]), ("Papaya", ["Banan"]), ("Rød peber", ["Tomat"])])
def test_beslaegtede_kendes_ogsaa_naar_familien_selv_skriver_dem(som, navn, ventet):
    ean = _ny(som["mor"], navn)
    assert _dom(som["mor"], ean)["foelges"] == ventet and _dom(som["anonym"], ean)["foelges"] == [], "en fremmed skal ikke se familiens liste"


def test_usynlige_tegn_fjernes(som):
    ean = _ny(som["mor"], "Man\x00go\u200b")
    assert _dom(som["mor"], ean)["product"]["name"] == "Mango"
    assert "\x00" not in _dom(som["mor"], ean)["product"]["name"]
    assert som["mor"].post(f"/api/products/{ean}/navn", json={"name": "Ki\x00wi"}).status_code == 200



def test_at_aabne_en_frugt_er_ikke_at_spoerge_om_den(frugt):
    ean = _alle()["Porrer"]
    for c in (frugt["mor"], frugt["dagplejer"]):
        _dom(c, ean)
    assert _koe(frugt["mor"])[ean]["reason"] == "frugt"
    _ny(frugt["dagplejer"], "Porrer")
    assert _koe(frugt["mor"])[ean]["reason"] == "loes"
