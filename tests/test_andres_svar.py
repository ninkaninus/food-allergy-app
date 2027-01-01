"""Andre familiers svar (0.67.0): »indeholder« advarer, »fri« er kun et forslag. Aldrig grønt eller rødt af det alene."""
import pytest

import app.main as m
from app.db import SessionLocal
from app.models import Product

from test_familier import to  # noqa: F401
from test_gentjek import EAN, som  # noqa: F401
from test_personer import M, hus  # noqa: F401

AE = "aeg"


@pytest.fixture
def par(to):  # noqa: F811
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        p.ingredients_text, p.navn_manuelt = "Hvedemel, vand, salt", "Kiks"
        p.ingredients_hash = m.ingredients_hash(p.ingredients_text)
        db.commit()
    return to


def _svar(c, **v):
    assert c.post(f"/api/products/{EAN}/confirm", json={"verdicts": v}).status_code == 200


def _dom(c, slug, vis="strict"):
    q = {"allergens": slug, "spor": f"{slug}:{vis}"}
    d = c.get(f"/api/scan/{EAN}", params=q).json()
    s = next(v["status"] for v in c.get("/api/soeg", params={**q, "q": "kiks"}).json()["varer"] if v["ean"] == EAN)
    assert s == d["result"], "listen og varen skal sige det samme"
    a = d["allergens"][0]
    return d["result"], a["basis"], a["anden"]


def test_indeholder_er_en_advarsel_med_det_samme(par):
    _svar(par["mor"], **{AE: "contains"})
    assert _dom(par["nabo"], AE) == ("caution", "anden_familie", "contains")
    assert EAN not in {v["ean"] for v in par["nabo"].get("/api/kopi").json()["varer"] if v["status"] == "safe"}
    # Hendes eget svar gælder. Men de er uenige om den samme opskrift, og det siges.
    _svar(par["nabo"], **{AE: "free"})
    assert _dom(par["nabo"], AE) == ("safe", "manual", "contains")
    _svar(par["mor"], **{AE: "free"})
    assert _dom(par["nabo"], AE) == ("safe", "manual", None)
    _svar(par["nabo"], **{AE: "contains"})
    assert _dom(par["nabo"], AE) == ("unsafe", "manual", None), "en, der er rød hos os, behøver ingen advarsel"
    _svar(par["mor"], **{AE: "contains"})
    assert _dom(par["mor"], AE)[0] == "unsafe"


def test_fri_er_kun_et_forslag(par):
    _svar(par["mor"], **{AE: "free"})
    assert _dom(par["nabo"], AE) == ("unverified", "not_found_in_text", "free")
    assert par["nabo"].get("/api/nye-allergier").json()["varer"] == [], "og aldrig et svar i flok af sig selv"


def test_nej_vinder_over_ja_og_motoren_over_begge(par):
    _svar(par["mor"], **{AE: "free"})
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        p.ingredients_text = "Hvedemel, æggepulver"
        db.commit()
    assert _dom(par["nabo"], AE)[:2] == ("unsafe", "text_match")


def test_et_svar_paa_en_anden_opskrift_siger_intet(par):
    _svar(par["mor"], **{AE: "contains"})
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        p.ingredients_text = "Hvedemel, vand, salt, sukker"
        p.ingredients_hash = m.ingredients_hash(p.ingredients_text)
        db.commit()
    assert _dom(par["nabo"], AE) == ("unverified", "not_found_in_text", None)


def test_roed_kun_paa_grund_af_spor_advarer_ikke_den_der_taaler_spor(par):
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        p.ingredients_text = "Hvedemel, vand. Kan indeholde spor af æg"
        p.ingredients_hash = m.ingredients_hash(p.ingredients_text)
        db.commit()
    prof = par["mor"].get("/api/profiles").json()[0]["id"]
    par["mor"].post(f"/api/profiles/{prof}/allergens", json={"slug": AE, "active": True, "severity": "spor_nej"})
    r = par["mor"].post(f"/api/products/{EAN}/confirm", json={"verdicts": {AE: "contains"}, "spor": {AE: "spor_nej"}})
    assert r.status_code == 200
    prof = par["nabo"].get("/api/profiles").json()[0]["id"]
    par["nabo"].post(f"/api/profiles/{prof}/allergens", json={"slug": AE, "active": True, "severity": "spor_ok"})
    assert _dom(par["nabo"], AE, "spor_ok")[1:] == ("not_found_in_text", None)


def test_hvem_det_er_siges_ikke(par):
    _svar(par["mor"], **{AE: "contains"})
    d = str(par["nabo"].get(f"/api/scan/{EAN}?allergens={AE}").json())
    assert "mor" not in d.replace("mormor", "") and "Vores" not in d
    assert _dom(par["nabo"], M)[2] is None, "kun om det, der spørges om"


def test_med_en_familie_er_intet_aendret(hus):  # noqa: F811
    _svar(hus["mor"], **{AE: "contains"})
    a = hus["mor"].get(f"/api/scan/{EAN}?allergens={AE},{M}").json()["allergens"]
    assert {x["anden"] for x in a} == {None}


def test_en_fremmed_ser_intet_om_de_andre_familier(par):
    """Uden login: ellers kunne hvem som helst læse ud af svarene, hvad naboens barn ikke tåler."""
    _svar(par["nabo"], **{AE: "contains"})
    assert _dom(par["mor"], AE)[:2] == ("caution", "anden_familie")
    assert _dom(par["anonym"], AE) == ("unverified", "not_found_in_text", None)
