"""To forældre med den samme vare åben, og et billede, der siger noget andet end svaret (0.73.0)."""
import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import app.main as m
from app import ocr_klient
from app.auth import hash_password
from app.db import SessionLocal, default_household
from app.models import ProductPhoto, User
from test_fortryd import EAN, PW, _dom, _gem, som  # noqa: F401


@pytest.fixture
def far(som):  # noqa: F811
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.email == "fortryd-far@example.dk")) is None:
            db.add(User(household_id=default_household(db).id, email="fortryd-far@example.dk", name="far", password_hash=hash_password(PW), role="curator"))
            db.commit()
    c = TestClient(m.app)
    assert c.post("/api/auth/login", json={"email": "fortryd-far@example.dk", "password": PW}).status_code == 200
    return c


def test_et_indeholder_der_kom_imens_bliver_ikke_groent(som, far):  # noqa: F811
    """Fars panel var åbnet, før der var et svar. Mor svarer »indeholder«. Hans »fri« må ikke vinde i stilhed."""
    assert _gem(som["mor"], {"maelkeprotein": "contains"}).status_code == 200
    r = _gem(far, {"maelkeprotein": "free", "aeg": "free"}, stod={})
    assert r.status_code == 409 and "Mælkeprotein" in r.json()["detail"] and "mor" in r.json()["detail"]
    assert _dom(som["mor"])[0] == "unsafe"
    # Har han set hendes svar, er det en rettelse.
    assert _gem(far, {"maelkeprotein": "free", "aeg": "free"}, stod={"maelkeprotein": "contains"}).status_code == 200
    assert _dom(som["mor"])[0] == "safe"


def test_et_nyere_billede_der_naevner_det_bliver_sagt(som, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(ocr_klient, "gemt_laesning", lambda f: ("læst", {"text": "Majs, sødmælk", "raw": ""}))
    with SessionLocal() as db:
        f = ProductPhoto(product_ean=EAN, slags="deklaration", fil="findes-ikke.jpg", bredde=1, hoejde=1,
                         taget_at=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(minutes=1), household_id=default_household(db).id)
        db.add(f); db.commit(); nr = f.id
    try:
        sti = f"/api/scan/{EAN}?allergens=maelkeprotein,aeg"
        for c in (som["mor"], som["dagplejer"], TestClient(m.app)):
            d = c.get(sti).json()
            assert d["result"] == "caution" and d["billedet_naevner"] == ["Mælkeprotein"], json.dumps(d)[:300]
        with SessionLocal() as db:
            db.get(ProductPhoto, nr).taget_at -= dt.timedelta(days=1); db.commit()
        d = som["mor"].get(sti).json()
        assert d["billedet_naevner"] == [] and d["result"] == "safe", "svaret er nyere end billedet"
    finally:
        with SessionLocal() as db:
            db.delete(db.get(ProductPhoto, nr)); db.commit()


def test_et_svar_fra_foer_frugten_skiftede_navn_laaser_ingen_ude(som, far):  # noqa: F811
    """Det gamle »indeholder« vises ikke mere, så det kan ikke stå i `stod`, og så fik han 409 hver gang."""
    ean = som["mor"].post("/api/loese", json={"name": "Prøvefrugt et"}).json()["ean"]
    assert _svar(som["mor"], ean, {"maelkeprotein": "contains"}) == 200
    assert som["mor"].post(f"/api/products/{ean}/navn", json={"name": "Prøvefrugt to"}).status_code == 200
    a = far.get(f"/api/scan/{ean}?allergens=maelkeprotein").json()["allergens"]
    assert _svar(far, ean, {"maelkeprotein": "free"}, {x["slug"]: x["state"] for x in a if x["basis"] == "manual"}) == 200


def _svar(c, ean, v, stod=None):
    return c.post(f"/api/products/{ean}/confirm", json={"verdicts": v, "stod": stod or {}}).status_code


def test_en_familie_der_ikke_tjekker_for_det_mangler_ikke_et_svar(monkeypatch):
    """En hjælper i to familier: den ene har svaret efter billedet, den anden har det slet ikke på listen."""
    nu = dt.datetime(2027, 1, 1)
    monkeypatch.setattr(ocr_klient, "gemt_laesning", lambda f: ("læst", {"text": "Majs, sødmælk", "raw": ""}))

    class D:
        def scalars(self, _):
            return [ProductPhoto(fil="x.jpg", taget_at=nu)]
    svar = lambda dage: type("V", (), {"basis": "manual", "state": "free", "decided_at": nu + dt.timedelta(days=dage)})()  # noqa: E731
    navn = lambda *f: m._billedet_naevner(D(), EAN, list(f))  # noqa: E731
    assert navn((["maelkeprotein"], {"maelkeprotein": svar(1)}), (["aeg"], {})) == []
    assert navn((["maelkeprotein"], {"maelkeprotein": svar(-1)}), (["aeg"], {})) == ["Mælkeprotein"]
    assert navn((["maelkeprotein"], {"maelkeprotein": svar(1)}), (["maelkeprotein"], {})) == ["Mælkeprotein"]
