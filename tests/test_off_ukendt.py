"""En vare, Open Food Facts ikke kender, spørges der kun om én gang i døgnet (0.46.0)."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import app.main as m
from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.models import Product, User
from app.off import Lookup

PW, EAN, A = "korrekt-hest-batteri-haefteklamme", "5700000000925", "maelkeprotein,aeg"


@pytest.fixture
def off(monkeypatch):
    init_db()
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.email == "ukendt@example.dk")) is None:
            db.add(User(household_id=default_household(db).id, email="ukendt@example.dk", name="U", password_hash=hash_password(PW), role="admin"))
            db.commit()
    c = TestClient(m.app)
    assert c.post("/api/auth/login", json={"email": "ukendt@example.dk", "password": PW}).status_code == 200
    kald, svar = [], {"nu": Lookup(found=False, error=None)}

    async def hent(ean, timeout=8.0):
        kald.append(ean)
        return svar["nu"]

    monkeypatch.setattr(m.off, "fetch_product", hent)
    c.post(f"/api/products/{EAN}/navn", json={"name": "Vores egen"})
    yield c, kald, svar
    c.delete(f"/api/products/{EAN}")


def _scan(c, **q):
    return c.get(f"/api/scan/{EAN}", params={"allergens": A, **q}).json()


def _spol(**tid):
    with SessionLocal() as db:
        db.get(Product, EAN).off_ukendt_at = m.now().replace(tzinfo=None) - dt.timedelta(**tid)
        db.commit()


def test_der_spoerges_kun_en_gang_og_svaret_er_det_samme(off):
    c, kald, _ = off
    foerste = _scan(c)
    anden = _scan(c)
    assert len(kald) == 1
    for d in (foerste, anden):
        d.pop("scan_id", None)
    assert foerste == anden


def test_dagen_efter_spoerges_der_igen_og_det_nye_taeller(off):
    """Får OFF varen, og nævner den mælk, må et grønt svar ikke blive stående i mere end et døgn."""
    c, kald, svar = off
    c.post(f"/api/products/{EAN}/confirm", json={"verdicts": {"maelkeprotein": "free", "aeg": "free"}, "ingredients_text": "Majs"})
    assert _scan(c)["result"] == "safe"
    svar["nu"] = Lookup(found=True, error=None, name="Majs", brand=None, quantity=None, image_url=None, ingredients_text="Majs, skummetmælkspulver",
                        ingredients_lang="da", ingredients=[], off_allergen_tags=[], off_trace_tags=[])
    _spol(hours=23)
    assert _scan(c)["result"] == "safe" and len(kald) == 1
    _spol(hours=25)
    assert _scan(c)["result"] == "unsafe" and len(kald) == 2
    with SessionLocal() as db:
        assert db.get(Product, EAN).off_ukendt_at is None


def test_en_fejl_huskes_ikke(off):
    c, kald, svar = off
    svar["nu"] = Lookup(found=False, error="timeout")
    _scan(c), _scan(c)
    assert len(kald) == 2


def test_familien_kan_spoerge_med_det_samme_og_et_ur_der_gaar_forkert_laaser_ikke(off):
    c, kald, _ = off
    _scan(c), _scan(c, refresh="true")
    assert len(kald) == 2
    _spol(days=-3)
    _scan(c)
    assert len(kald) == 3


def test_at_scanne_aendrer_ikke_hvornaar_varen_sidst_er_rettet(off):
    c, _, _ = off
    with SessionLocal() as db:
        foer = db.get(Product, EAN).updated_at
    _scan(c)
    with SessionLocal() as db:
        assert db.get(Product, EAN).updated_at == foer
