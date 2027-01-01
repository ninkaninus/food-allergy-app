"""Flere personer (0.63.0). Den farlige retning: en farve, der er regnet ud for den forkerte."""
import pytest
from sqlalchemy import delete, select

import app.main as m
from app.db import SessionLocal, default_household
from app.models import Person, PersonValg, Product, Profile, ProfileAllergen, Svarlog, Verdict

from test_gentjek import EAN, NY, som  # noqa: F401

M, AE, S = "maelkeprotein", "aeg", "soja"


@pytest.fixture
def hus(som):  # noqa: F811
    """Barnet: mælk, og spor er i orden."""
    def nulstil():
        with SessionLocal() as db:
            for t in (Person, PersonValg, Svarlog):
                db.execute(delete(t))
            db.commit()
    nulstil()
    with SessionLocal() as db:
        prof = db.scalar(select(Profile).where(Profile.household_id == default_household(db).id))
        foer = {pa.id: (pa.active, pa.severity) for pa in prof.allergens}
        for pa in prof.allergens:
            pa.active, pa.severity = pa.allergen.slug == M, "spor_ok" if pa.allergen.slug == M else "strict"
        db.execute(delete(Verdict).where(Verdict.product_ean.in_((EAN, NY))))
        db.commit()
    yield som
    nulstil()
    with SessionLocal() as db:
        for i, (a, sv) in foer.items():
            pa = db.get(ProfileAllergen, i)
            pa.active, pa.severity = a, sv
        db.commit()


def _ny(c, navn, allergener, delt=True):
    r = c.post("/api/personer", json={"navn": navn, "allergener": allergener, "delt": delt})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _vaelg(c, *ider):
    r = c.post("/api/personer/valg", json={"valgte": list(ider)})
    assert r.status_code == 200, r.text
    return r.json()


def _svar(c, ean=EAN, **v):
    r = c.post(f"/api/products/{ean}/confirm", json={"verdicts": v})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def _scan(c, ean=EAN):
    t = c.get("/api/personer").json()       # som siden: sættet OG valget om spor
    d = c.get(f"/api/scan/{ean}", params={"allergens": ",".join(t["slugs"]), "spor": ",".join(f"{k}:{v}" for k, v in t["spor"].items())}).json()
    return d["result"], {p["navn"]: p["result"] for p in d["personer"]}


def test_uden_flere_er_alt_som_foer(hus):
    d = hus["mor"].get("/api/profiles").json()[0]["tjekker"]
    assert (d["slugs"], d["spor"]) == ([M], {M: "spor_ok"}) and [p["valgt"] for p in d["personer"]] == [True]
    assert _svar(hus["mor"], **{M: "free"}) == "safe" and _scan(hus["mor"]) == ("safe", {})


def test_en_farve_til_hver_og_det_vaerste_samlet(hus):
    b = _ny(hus["mor"], "B", {M: "strict", AE: "strict"})
    _svar(hus["mor"], **{M: "free", AE: "contains"})
    assert _scan(hus["mor"]) == ("safe", {})            # hun har ikke valgt B til
    _vaelg(hus["mor"], 0, b)
    assert _scan(hus["mor"]) == ("unsafe", {"": "safe", "B": "unsafe"})
    _vaelg(hus["mor"], b)
    assert _scan(hus["mor"]) == ("unsafe", {"B": "unsafe"})


def test_dagplejeren_tjekker_for_begge_uden_at_goere_noget(hus):
    _svar(hus["mor"], **{M: "free"})
    assert _scan(hus["dagplejer"]) == ("safe", {})
    b = _ny(hus["mor"], "B", {AE: "strict"})
    r, p = _scan(hus["dagplejer"])
    assert r != "safe" and p[""] == "safe" and p["B"] == "unverified"
    # Vælger hun B fra, gælder det kun hende, og en ny person kommer med af sig selv.
    _vaelg(hus["dagplejer"], 0)
    assert _scan(hus["dagplejer"]) == ("safe", {})
    _ny(hus["mor"], "C", {S: "strict"})
    assert set(_scan(hus["dagplejer"])[1]) == {"", "C"}
    assert b in {p["id"] for p in hus["dagplejer"].get("/api/personer").json()["personer"]}


def test_en_foraelders_egen_liste_ser_hjaelperen_ikke(hus):
    p = _ny(hus["mor"], "Mor selv", {AE: "strict"}, delt=False)
    d = hus["dagplejer"].get("/api/profiles")
    assert "Mor selv" not in d.text and AE not in d.json()[0]["tjekker"]["slugs"]
    assert hus["dagplejer"].post("/api/personer/valg", json={"valgte": [p]}).status_code == 400
    assert "Mor selv" in hus["far"].get("/api/personer").text


def test_barnets_ja_til_spor_gaelder_ikke_en_anden(hus):
    """Barnet må få spor af mælk, B må ikke. Teksten nævner spor."""
    from app.models import Product
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        p.ingredients_text = "Mel, vand. Kan indeholde spor af mælk"
        p.ingredients_hash = m.ingredients_hash(p.ingredients_text)
        db.commit()
    assert _svar(hus["mor"], **{M: "free"}) == "safe"
    b = _ny(hus["mor"], "B", {M: "spor_nej"})
    d = _vaelg(hus["mor"], 0, b)
    assert d["spor"] == {M: "spor_nej"}
    r, p = _scan(hus["mor"])
    assert p[""] == "safe" and p["B"] == "unsafe" and r == "unsafe"
    assert hus["mor"].get("/api/kopi").json()["spor"] == {M: "spor_nej"}


def test_listen_mangler_svar_er_barnets(hus):
    _svar(hus["mor"], **{M: "free"})
    assert EAN not in {v["ean"] for v in hus["mor"].get("/api/queue").json()}
    b = _ny(hus["mor"], "B", {AE: "strict"})
    _vaelg(hus["mor"], 0, b)
    assert _scan(hus["mor"])[0] != "safe"
    assert EAN not in {v["ean"] for v in hus["mor"].get("/api/queue").json()}
    # Svaret på B's allergen er fælles, og varen er stadig besvaret for barnet.
    assert _svar(hus["mor"], **{M: "free", AE: "free"}) == "safe"
    assert _scan(hus["mor"]) == ("safe", {"": "safe", "B": "safe"})


def test_i_stedet_og_kopien_gaelder_alle_valgte(hus):
    b = _ny(hus["mor"], "B", {AE: "strict"})
    _vaelg(hus["mor"], 0, b)
    k = hus["mor"].get("/api/kopi").json()
    assert set(k["slugs"]) == {M, AE}
    _svar(hus["mor"], **{M: "free", AE: "contains"})
    assert {v["ean"]: v["status"] for v in hus["mor"].get("/api/kopi").json()["varer"]}[EAN] == "unsafe"


def test_aldrig_ingen_og_en_slettet_forsvinder(hus):
    b = _ny(hus["mor"], "B", {AE: "strict"})
    assert hus["mor"].post("/api/personer/valg", json={"valgte": []}).status_code == 400
    _vaelg(hus["mor"], b)
    assert hus["far"].delete(f"/api/personer/{b}").status_code == 200
    d = hus["mor"].get("/api/personer").json()
    assert d["slugs"] == [M] and [p["valgt"] for p in d["personer"]] == [True]


def test_kun_foraeldre_retter_og_uden_login_ses_intet(hus):
    b = _ny(hus["mor"], "B", {AE: "strict"})
    krop = {"navn": "X", "allergener": {AE: "strict"}}
    for c, kode in ((hus["dagplejer"], 403), (hus["anonym"], 401)):
        assert c.post("/api/personer", json=krop).status_code == kode
        assert c.put(f"/api/personer/{b}", json=krop).status_code == kode
        assert c.put("/api/personer/0", json={"navn": "X"}).status_code == kode
        assert c.delete(f"/api/personer/{b}").status_code == kode
    assert hus["anonym"].get("/api/personer").status_code == 401
    d = hus["anonym"].get(f"/api/scan/{EAN}?allergens={M}").json()
    assert d["personer"] == []
    for daarlig in ({"navn": " ", "allergener": {AE: "strict"}}, {"navn": "X", "allergener": {}},
                    {"navn": "X", "allergener": {"findes-ikke": "strict"}}, {"navn": "X", "allergener": {AE: "ja"}}):
        assert hus["mor"].post("/api/personer", json=daarlig).status_code == 400


def test_barnet_kan_faa_et_kaldenavn(hus):
    assert hus["mor"].put("/api/personer/0", json={"navn": " A "}).status_code == 200
    _ny(hus["mor"], "B", {AE: "strict"})
    assert [p["navn"] for p in hus["dagplejer"].get("/api/personer").json()["personer"]] == ["A", "B"]
    with SessionLocal() as db:
        nr = db.scalar(select(Person.id).where(Person.barnet.is_(True)))
    assert hus["mor"].delete(f"/api/personer/{nr}").status_code == 404      # det er ikke en person
    assert hus["mor"].put("/api/personer/0", json={"navn": ""}).status_code == 200
    assert hus["mor"].get("/api/personer").json()["personer"][0]["navn"] == ""


def _spor_vare(hus):
    """En vare med »kan indeholde spor af mælk«, svaret fri, mens spor er i orden for barnet."""
    with SessionLocal() as db:
        db.get(Product, EAN).ingredients_text = "Mel. Kan indeholde spor af mælk."
        db.commit()
    p = hus["mor"].get("/api/profiles").json()[0]["id"]
    assert hus["mor"].post(f"/api/profiles/{p}/allergens", json={"slug": M, "active": True, "severity": "spor_ok"}).status_code == 200
    _svar(hus["mor"], **{M: "free"})


def _opslag(c, spor):
    d = c.get(f"/api/scan/{EAN}", params={"allergens": M, **({"spor": f"{M}:{spor}"} if spor else {})}).json()
    s = c.get("/api/soeg", params={"allergens": M, "q": "kiks", **({"spor": f"{M}:{spor}"} if spor else {})}).json()
    return d["result"], next(v["status"] for v in s["varer"] if v["ean"] == EAN)


def test_skiftet_paa_en_anden_telefon_giver_ikke_groen_med_barnets_ja_til_spor(hus):
    """Valget følger kontoen. Den ene telefon viser stadig B, der ikke tåler spor (0.63.0)."""
    _spor_vare(hus)
    b = _ny(hus["mor"], "B", {M: "strict"})
    _vaelg(hus["mor"], b)
    _vaelg(hus["mor"], 0)                              # på den anden telefon
    assert "safe" not in _opslag(hus["mor"], "strict")
    assert _opslag(hus["mor"], "spor_ok") == ("safe", "safe")
    assert "safe" not in _opslag(hus["mor"], None), "en ældre side siger det ikke: så det strengeste"


def test_en_anden_goer_ikke_barnets_svar_svagere(hus):
    _spor_vare(hus)
    p = hus["mor"].get("/api/profiles").json()[0]["id"]
    hus["mor"].post(f"/api/profiles/{p}/allergens", json={"slug": M, "active": True, "severity": "strict"})
    _svar(hus["mor"], **{M: "free"})
    foer = _opslag(hus["mor"], "strict")
    _vaelg(hus["mor"], _ny(hus["mor"], "B", {M: "spor_ok"}))
    _svar(hus["mor"], **{M: "free"})
    _vaelg(hus["mor"], 0)
    assert _opslag(hus["mor"], "strict") == foer


def test_kopien_siger_selv_hvem_den_gaelder(hus):
    b = _ny(hus["mor"], "B", {AE: "strict"})
    _vaelg(hus["mor"], b)
    k = hus["mor"].get("/api/kopi").json()
    assert k["slugs"] == [AE] and [p["id"] for p in k["personer"] if p["valgt"]] == [b]


def test_historikken_roeber_ikke_en_liste_der_ikke_er_delt(hus):
    _vaelg(hus["mor"], _ny(hus["mor"], "Mor", {S: "strict"}, delt=False))
    _svar(hus["mor"], **{S: "contains"})
    navn = m.RULES.allergens[S]["meta"]["name_da"]
    assert navn in hus["mor"].get(f"/api/products/{EAN}/historik").text
    assert navn not in hus["dagplejer"].get(f"/api/products/{EAN}/historik").text


def test_store_tal_og_nul_i_navnet_giver_ikke_500(hus):
    assert hus["mor"].put(f"/api/personer/{10**20}", json={"navn": "x", "allergener": {AE: "strict"}}).status_code == 404
    assert hus["mor"].post("/api/personer", json={"navn": "a\x00b", "allergener": {AE: "strict"}}).status_code == 200
