"""»Hvad kan vi købe i stedet?« (0.61.0). Kun varer, der ER sikre for det samme sæt."""
import datetime as dt

import pytest
from sqlalchemy import delete

import app.main as m
from app.db import SessionLocal
from app.models import Gentjek, Product, ReviewItem, Svarlog, Verdict

from test_gentjek import som  # noqa: F401

E = {n: f"57000000093{i:02d}" for i, n in enumerate(
    ("roed", "margarine", "ost", "uenig", "ubesvaret", "aeg", "broed", "andet", "margarine2", "margarine3", "margarine4"))}
NAVN = {"roed": "Lurpak smør", "margarine": "Bagemargarine", "ost": "Vegansk ost", "uenig": "Plantemargarine",
        "ubesvaret": "Margarine lys", "aeg": "Margarine med æg", "broed": "Rugbrød", "andet": "Zzyx",
        "margarine2": "Margarine A", "margarine3": "Margarine B", "margarine4": "Margarine C"}


@pytest.fixture
def varer(som):  # noqa: F811
    def ryd(db):
        for model in (Gentjek, Verdict, ReviewItem, Svarlog):
            db.execute(delete(model).where(model.product_ean.in_(E.values())))
        db.execute(delete(Product).where(Product.ean.in_(E.values())))
        db.commit()
    with SessionLocal() as db:
        ryd(db)

    def lav(*navne, **svar):
        with SessionLocal() as db:
            for n in ("roed", *navne):
                db.add(Product(ean=E[n], navn_manuelt=NAVN[n], ingredients_text="Vand", source="off",
                               fetched_at=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)))
            db.commit()
        for n in ("roed", *navne):
            if n == "ubesvaret":
                continue
            v = {"maelkeprotein": "contains" if n == "roed" else "free", "aeg": "contains" if n == "aeg" else "free"}
            assert som["mor"].post(f"/api/products/{E[n]}/confirm", json={"verdicts": v}).status_code == 200
    yield som, lav
    with SessionLocal() as db:
        ryd(db)


def _hent(c, ean=None, saet="maelkeprotein,aeg"):
    r = c.get(f"/api/products/{ean or E['roed']}/i-stedet?allergens={saet}")
    assert r.status_code == 200, r.text
    return r.json()


def test_samme_slags_foer_resten_af_hylden(varer):
    som, lav = varer
    lav("margarine", "ost", "broed")
    d = _hent(som["mor"])
    assert d["samme"] and [v["navn"] for v in d["varer"]] == ["Bagemargarine"]


def test_ellers_fra_samme_hylde_og_aldrig_fra_en_anden(varer):
    som, lav = varer
    lav("ost", "broed")
    d = _hent(som["mor"])
    assert m.gruppe(NAVN["roed"], m._soegenoegle) == m.gruppe(NAVN["ost"], m._soegenoegle)
    assert not d["samme"] and "Vegansk ost" in [v["navn"] for v in d["varer"]]
    assert "Rugbrød" not in [v["navn"] for v in d["varer"]]


def test_kun_det_der_er_sikkert_for_hele_saettet(varer):
    """Den farlige retning: ubesvaret, rød for noget andet eller en, nogen er uenig i."""
    som, lav = varer
    lav("margarine", "ubesvaret", "aeg", "uenig")
    assert som["dagplejer"].post(f"/api/products/{E['uenig']}/gentjek", json={"tekst": ""}).status_code == 200
    assert [v["navn"] for v in _hent(som["mor"])["varer"]] == ["Bagemargarine"]
    # Uden æg i sættet er den med æg i orden.
    assert "Margarine med æg" in [v["navn"] for v in _hent(som["mor"], saet="maelkeprotein")["varer"]]


def test_hoejst_tre_og_aldrig_varen_selv(varer):
    som, lav = varer
    lav("margarine", "margarine2", "margarine3", "margarine4")
    d = _hent(som["mor"])
    assert len(d["varer"]) == 3
    assert E["margarine"] not in [v["ean"] for v in _hent(som["mor"], E["margarine"])["varer"]]


def test_uden_hylde_gaettes_der_ikke(varer):
    som, lav = varer
    lav("andet", "margarine")
    assert _hent(som["mor"], E["andet"])["varer"] == []
    assert som["mor"].get(f"/api/products/{E['roed']}/i-stedet?allergens=findes-ikke").status_code == 400
