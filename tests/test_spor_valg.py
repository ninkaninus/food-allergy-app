"""
Gælder allergien også spor? (0.42.0) Familien vælger for hvert allergen: se efter hver
gang (som altid), spor er også et nej, eller spor er i orden.
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import app.main as m
from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.models import Product, Profile, User, Verdict, now
from app.matcher import ingredients_hash

PW, EAN = "korrekt-hest-batteri-haefteklamme", "5700000000421"
SPOR = "Hvedemel, sukker. Kan indeholde spor af mælk."
SAET = "maelkeprotein,aeg"


@pytest.fixture
def som():
    init_db()
    ud = {"anonym": TestClient(m.app)}
    with SessionLocal() as db:
        hh = default_household(db).id
        for navn, rolle in (("mor", "admin"), ("dagplejer", "contributor")):
            if db.scalar(select(User).where(User.email == f"spor-{navn}@example.dk")) is None:
                db.add(User(household_id=hh, email=f"spor-{navn}@example.dk", name=navn, password_hash=hash_password(PW), role=rolle))
        db.commit()
        ud["profil"] = db.scalar(select(Profile.id).where(Profile.household_id == hh))
    for navn in ("mor", "dagplejer"):
        ud[navn] = TestClient(m.app)
        assert ud[navn].post("/api/auth/login", json={"email": f"spor-{navn}@example.dk", "password": PW}).status_code == 200
    foer = {a["slug"]: a for a in ud["mor"].get("/api/profiles").json()[0]["allergens"]}
    for s, a in foer.items():
        ud["mor"].post(f"/api/profiles/{ud['profil']}/allergens", json={"slug": s, "active": s in SAET.split(","), "severity": "strict"})
    _vare(SPOR)
    yield ud
    for s, a in foer.items():
        ud["mor"].post(f"/api/profiles/{ud['profil']}/allergens", json={"slug": s, "active": a["active"], "severity": "strict"})
    ud["mor"].delete(f"/api/products/{EAN}")


def _vare(tekst, **kw):
    with SessionLocal() as db:
        p = db.get(Product, EAN) or Product(ean=EAN)
        p.name, p.ingredients_text, p.ingredients_hash = "Kiks", tekst, ingredients_hash(tekst)
        p.fetched_at, p.off_allergen_tags, p.off_trace_tags = now().replace(tzinfo=None), [], []
        for k, v in kw.items():
            setattr(p, k, v)
        db.add(p)
        db.commit()


def _valg(som, valg, slug="maelkeprotein"):
    r = som["mor"].post(f"/api/profiles/{som['profil']}/allergens", json={"slug": slug, "active": True, "severity": valg})
    assert r.status_code == 200


def _scan(c):
    d = c.get(f"/api/scan/{EAN}?allergens={SAET}").json()
    return d["result"], next(a for a in d["allergens"] if a["slug"] == "maelkeprotein")


def _fri(som, set_=None, tekst=SPOR):
    """`set_`: valget, skærmen viste. Ellers det, der gælder nu, som siden sender det."""
    nu = {a["slug"]: a["severity"] for a in som["mor"].get("/api/profiles").json()[0]["allergens"]}
    assert som["mor"].post(f"/api/products/{EAN}/confirm", json={
        "verdicts": {"maelkeprotein": "free", "aeg": "free"}, "ingredients_text": tekst,
        "spor": nu if set_ is None else {"maelkeprotein": set_}}).status_code == 200


def _soeg(c):
    return next(v for v in c.get(f"/api/soeg?q=kiks&allergens={SAET}").json()["varer"] if v["ean"] == EAN)


def test_uden_et_valg_er_alt_som_foer(som):
    res, a = _scan(som["mor"])
    assert (res, a["state"], a["spor_ok"]) == ("caution", "trace_risk", False)
    _fri(som)
    assert _scan(som["mor"])[0] == "safe"


def test_spor_er_ogsaa_et_nej(som):
    _valg(som, "spor_nej")
    for hvem in ("mor", "dagplejer"):
        res, a = _scan(som[hvem])
        assert (res, a["state"], a["basis"]) == ("unsafe", "contains", "trace_statement")
    v = _soeg(som["mor"])
    assert v["status"] == "unsafe" and v["problemer"] == ["spor af mælkeprotein"], "ikke »mælkeprotein«: det er ikke i varen"
    assert som["mor"].post("/api/tjek", json={"text": SPOR}).json()["allergens"][0]["state"] == "contains"


def test_et_fri_fra_foer_gaelder_ikke_naar_spor_bliver_et_nej(som):
    _fri(som)
    _valg(som, "spor_nej")
    res, a = _scan(som["mor"])
    assert res == "unsafe" and a["stale"] is False, "opskriften er ikke ændret, det er reglen"
    assert _soeg(som["mor"])["status"] == "unsafe"
    # Et menneske kan stadig svare fri, med det nye valg foran sig.
    _fri(som)
    assert _scan(som["mor"])[0] == "safe"


def test_kun_varer_der_naevner_spor_bliver_roert(som):
    _vare("Hvedemel, sukker. Kan indeholde spor af æg.")
    som["mor"].post(f"/api/products/{EAN}/confirm", json={"verdicts": {"maelkeprotein": "free", "aeg": "free"}})
    _valg(som, "spor_nej")
    assert _scan(som["mor"])[0] == "safe"


def test_spor_i_orden_giver_ingen_advarsel_men_bliver_aldrig_fri_af_sig_selv(som):
    _valg(som, "spor_ok")
    res, a = _scan(som["mor"])
    assert (res, a["state"], a["spor_ok"]) == ("unverified", "unknown", True)
    assert som["mor"].post("/api/tjek", json={"text": SPOR}).json()["allergens"][0]["state"] == "unknown"
    _fri(som)
    res, a = _scan(som["dagplejer"])
    assert res == "safe" and a["spor_ok"] is True, "det står der stadig"


def test_maelk_i_listen_er_roed_ogsaa_naar_spor_er_i_orden(som):
    _valg(som, "spor_ok")
    _vare("Hvedemel, skummetmælk. Kan indeholde spor af mælk.")
    assert _scan(som["mor"])[0] == "unsafe"


def test_en_fremmed_arver_ikke_at_spor_er_i_orden(som):
    _valg(som, "spor_ok")
    _fri(som)
    assert _scan(som["mor"])[0] == "safe"
    assert _scan(som["anonym"])[0] == "caution" and _soeg(som["anonym"])["status"] == "caution"


@pytest.mark.parametrize("nyt, ventet", [("strict", "caution"), ("spor_nej", "unsafe")])
def test_fri_mens_spor_var_i_orden_er_ikke_et_svar_paa_et_strengere_valg(som, nyt, ventet):
    _valg(som, "spor_ok")
    _fri(som)
    _valg(som, nyt)
    assert _scan(som["mor"])[0] == ventet
    if nyt == "strict":
        assert EAN in [v["ean"] for v in som["mor"].get("/api/queue").json()], "og der bliver spurgt"


def test_et_nyt_spor_der_kom_mens_spor_var_i_orden(som, monkeypatch):
    """Svaret er givet, før sporet kom. Bliver spor siden vigtigt, skal der spørges."""
    _vare("Hvedemel, sukker")
    som["mor"].post(f"/api/products/{EAN}/confirm", json={"verdicts": {"maelkeprotein": "free", "aeg": "free"}, "ingredients_text": "Hvedemel, sukker"})
    _valg(som, "spor_ok")

    async def hent(ean, timeout=8.0):
        return dict(found=True, error=None, name="Kiks", brand=None, quantity=None, image_url=None, ingredients_text=None,
                    ingredients_lang=None, ingredients=[], off_allergen_tags=[], off_trace_tags=["en:milk"])

    monkeypatch.setattr(m.off, "fetch_product", hent)
    assert som["mor"].get(f"/api/scan/{EAN}?allergens={SAET}&refresh=true").json()["result"] == "safe"
    _valg(som, "strict")
    assert _scan(som["mor"])[0] != "safe"


def test_valget_overlever_at_allergenet_slaas_fra_og_til(som):
    _valg(som, "spor_nej")
    for til in (False, True):
        som["mor"].post(f"/api/profiles/{som['profil']}/allergens", json={"slug": "maelkeprotein", "active": til})
    assert _scan(som["mor"])[0] == "unsafe"


def test_kun_familien_kan_vaelge_og_kun_mellem_de_tre(som):
    sti = f"/api/profiles/{som['profil']}/allergens"
    krop = {"slug": "maelkeprotein", "active": True, "severity": "spor_ok"}
    assert som["dagplejer"].post(sti, json=krop).status_code == 403
    assert som["anonym"].post(sti, json=krop).status_code == 401
    assert som["mor"].post(sti, json={**krop, "severity": "hvadsomhelst"}).status_code == 400
    assert _scan(som["mor"])[0] == "caution"


def test_et_svar_fra_foer_valget_fandtes_taeller_som_se_efter(som):
    _fri(som)
    with SessionLocal() as db:
        for v in db.scalars(select(Verdict).where(Verdict.product_ean == EAN)):
            v.spor_valg = None
        db.commit()
    assert _scan(som["mor"])[0] == "safe"
    _valg(som, "spor_nej")
    assert _scan(som["mor"])[0] == "unsafe"


LISTE_EFTER_SPOR = "Hvedemel, olie (kan indeholde spor af soja), smør, salt"


def test_en_liste_efter_sporet_skjules_ikke_naar_spor_er_i_orden(som, monkeypatch):
    _vare("Hvedemel, salt")
    _fri(som, tekst="Hvedemel, salt")
    _valg(som, "spor_ok")

    async def hent(ean, timeout=8.0):
        return dict(found=True, error=None, name="Kiks", brand=None, quantity=None, image_url=None, ingredients_text=LISTE_EFTER_SPOR,
                    ingredients_lang="da", ingredients=[], off_allergen_tags=[], off_trace_tags=[])

    monkeypatch.setattr(m.off, "fetch_product", hent)
    assert som["mor"].get(f"/api/scan/{EAN}?allergens={SAET}&refresh=true").json()["result"] == "unsafe"
    assert som["mor"].post("/api/tjek", json={"text": LISTE_EFTER_SPOR}).json()["allergens"][0]["state"] == "contains"


@pytest.mark.parametrize("tekst", [None, "Hvedemel, sukker", "Hvedemel. Kan indeholde spor af andre allergener.",
                                   "Hvedemel. Kan indeholde spor af malk."])
def test_fri_mens_spor_var_i_orden_gaelder_aldrig_et_strengere_valg(som, tekst):
    """Hun kan have læst sporet på pakken. Appens tekst behøver ikke nævne det."""
    _valg(som, "spor_ok")
    _vare(tekst)
    _fri(som, tekst=tekst)
    assert _scan(som["mor"])[0] == "safe"
    assert _scan(som["anonym"])[0] != "safe" and _soeg(som["anonym"])["status"] != "safe"
    for nyt in ("spor_nej", "strict"):
        _valg(som, nyt)
        assert _scan(som["mor"])[0] != "safe" and _soeg(som["mor"])["status"] != "safe"


def test_se_efter_til_i_orden_og_tilbage_beholder_svaret(som):
    _fri(som)
    _valg(som, "spor_ok")
    som["mor"].get(f"/api/scan/{EAN}?allergens={SAET}&refresh=true")
    _valg(som, "strict")
    assert _scan(som["mor"])[0] == "safe"


@pytest.mark.parametrize("saa", ["spor_ok", "strict", "noget andet"])
def test_et_panel_fra_foer_valget_er_ikke_et_svar_paa_det_nye(som, saa):
    _valg(som, "spor_nej")
    _fri(som, saa)
    assert _scan(som["mor"])[0] == "unsafe"
    _fri(som, "spor_nej")
    assert _scan(som["mor"])[0] == "safe"


def test_et_fejllaest_spor_vejer_ogsaa(som):
    _vare("Hvedemel. Kan indeholde spor af malk.")
    _fri(som, tekst="Hvedemel. Kan indeholde spor af malk.")
    _valg(som, "spor_nej")
    assert _scan(som["mor"])[0] != "safe"
