"""Kun almindelige fotos bliver åbnet (0.43.1): de sjældne slags er en unødig vej ind."""
import io
import pathlib
import re

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

import app.main as m
from app import ocr
from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.models import User

ROD = pathlib.Path(__file__).resolve().parents[1]
PW, EAN = "korrekt-hest-batteri-haefteklamme", "5700000000512"


@pytest.fixture
def c():
    init_db()
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.email == "typer@example.dk")) is None:
            db.add(User(household_id=default_household(db).id, email="typer@example.dk", name="T", password_hash=hash_password(PW), role="admin"))
            db.commit()
    c = TestClient(m.app)
    assert c.post("/api/auth/login", json={"email": "typer@example.dk", "password": PW}).status_code == 200
    yield c
    c.delete(f"/api/products/{EAN}")


def _fil(slags):
    b = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(b, slags)
    return b.getvalue()


def _send(c, slags):
    return c.post(f"/api/products/{EAN}/foto?slags=front", files={"image": ("x.jpg", _fil(slags), "image/jpeg")})


@pytest.mark.parametrize("slags", ["JPEG", "PNG", "WEBP"])
def test_almindelige_fotos(c, slags):
    assert _send(c, slags).status_code == 200


def test_en_jpeg_med_to_billeder_i(c):
    """MPO: sådan gemmer nogle telefoner. Den er en JPEG udefra."""
    b = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(b, "MPO", save_all=True, append_images=[Image.new("RGB", (60, 40), "red")])
    r = c.post(f"/api/products/{EAN}/foto?slags=front", files={"image": ("x.jpg", b.getvalue(), "image/jpeg")})
    assert r.status_code == 200


@pytest.mark.parametrize("slags", ["TIFF", "BMP", "GIF", "TGA", "PPM"])
def test_alt_andet_afvises_ogsaa_naar_det_hedder_jpg(c, slags):
    r = _send(c, slags)
    assert r.status_code == 400 and "JPG" in r.json()["detail"]
    assert ocr.read_declaration(_fil(slags))["ok"] is False


def test_intet_sted_aabner_et_billede_uden_at_sige_hvilke_slags():
    for fil in [*(ROD / "app").glob("*.py"), *(ROD / "ocr_service").glob("*.py")]:
        for kald in re.findall(r"Image\.open\(.*", fil.read_text(encoding="utf-8")):
            assert "BytesIO" not in kald or "formats=" in kald, (fil.name, kald)


def test_telefonen_bruger_altid_https(c):
    assert "max-age=31536000" in c.get("/healthz").headers["strict-transport-security"]


def test_undtagelsen_i_sikkerhedstjekket_holder():
    """CVE-2026-137940 er sprunget over i .github/workflows/sikkerhed.yml, fordi appen
    ikke bruger ImageMath. Begynder den på det, gælder undtagelsen ikke."""
    for mappe in ("app", "ocr_service"):
        for fil in (ROD / mappe).glob("*.py"):
            assert "ImageMath" not in fil.read_text(encoding="utf-8"), fil.name
