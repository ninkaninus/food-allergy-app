"""Uden login kan man slå en vare op, men ikke oprette den (familiens beslutning 1. januar 2027, 0.74.0)."""
import pytest
from sqlalchemy import func, select

import app.main as m
from app.db import Base, SessionLocal
from app.models import Product
from app.off import Lookup

from test_gentjek import EAN, som  # noqa: F401

UKENDT = "5700000009092"


@pytest.fixture
def off(som, monkeypatch):  # noqa: F811
    async def hent(ean, timeout=8.0):
        return Lookup(found=True, name="Fremmed kiks", brand="X", quantity="200 g", image_url=None, ingredients_text="Hvedemel, sødmælk",
                      ingredients_lang="da", off_allergen_tags=[], off_trace_tags=[], ingredients=None)
    monkeypatch.setattr(m.off, "fetch_product", hent)
    yield som
    som["mor"].delete(f"/api/products/{UKENDT}")


def _alt():
    with SessionLocal() as db:
        return {t.name: db.scalar(select(func.count()).select_from(t)) for t in Base.metadata.sorted_tables}


def test_opslaget_viser_svaret_men_gemmer_intet(off):
    foer = _alt()
    for _ in range(2):
        d = off["anonym"].get(f"/api/scan/{UKENDT}?allergens=maelkeprotein,aeg").json()
        assert d["found"] and d["result"] == "unsafe" and d["product"]["name"] == "Fremmed kiks" and d["gemt"] is False
        assert "sødmælk" in d["product"]["ingredients_text"]
    assert _alt() == foer, "et opslag uden login må ikke efterlade noget"
    assert all(v["ean"] != UKENDT for v in off["anonym"].get("/api/soeg?allergens=maelkeprotein&q=fremmed").json()["varer"])
    assert off["anonym"].get(f"/api/products/{UKENDT}/i-stedet?allergens=maelkeprotein").status_code == 200


@pytest.mark.parametrize("hvem", ["mor", "dagplejer"])
def test_med_login_gemmes_den_og_saa_kan_alle_finde_den(off, hvem):
    off[hvem].get(f"/api/scan/{UKENDT}?allergens=maelkeprotein")
    with SessionLocal() as db:
        assert db.get(Product, UKENDT).name == "Fremmed kiks"
    assert any(v["ean"] == UKENDT for v in off["anonym"].get("/api/soeg?allergens=maelkeprotein&q=fremmed").json()["varer"])


def test_en_vare_vi_kender_bliver_stadig_frisket_op_uden_login(off):
    """Nævner Open Food Facts noget nyt, skal det ses, uanset hvem der scanner."""
    with SessionLocal() as db:
        db.get(Product, EAN).fetched_at = None
        db.commit()
    off["anonym"].get(f"/api/scan/{EAN}?allergens=maelkeprotein")
    with SessionLocal() as db:
        assert db.get(Product, EAN).name == "Fremmed kiks"


@pytest.mark.parametrize("sti, krop", [(f"/api/products/{UKENDT}/navn", {"name": "Hej"}), (f"/api/products/{UKENDT}/confirm", {"verdicts": {}}), ("/api/loese", {"name": "Hej"})])
def test_ingen_anden_vej_uden_login(off, sti, krop):
    foer = _alt()
    assert off["anonym"].post(sti, json=krop).status_code == 401 and _alt() == foer
