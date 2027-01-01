"""Store filer og mange billeder på én gang (0.44.1)."""
import asyncio
import io
import threading
import time

import pytest
from fastapi import UploadFile
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

import app.main as m
from app import ocr
from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.models import User

PW, EAN = "korrekt-hest-batteri-haefteklamme", "5700000000529"


@pytest.fixture
def c():
    init_db()
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.email == "store@example.dk")) is None:
            db.add(User(household_id=default_household(db).id, email="store@example.dk", name="S", password_hash=hash_password(PW), role="admin"))
            db.commit()
    c = TestClient(m.app)
    assert c.post("/api/auth/login", json={"email": "store@example.dk", "password": PW}).status_code == 200
    yield c
    c.delete(f"/api/products/{EAN}")


def _raa(headers, stykker, sti="/api/ocr"):
    """Som en fremmed, der selv bestemmer, hvor meget der sendes. Returnerer (status, læst)."""
    ud, laest = {}, []

    async def modtag():
        if len(laest) >= stykker:
            return {"type": "http.request", "body": b"", "more_body": False}
        laest.append(1)
        return {"type": "http.request", "body": b"x" * 256 * 1024, "more_body": True}

    async def send(b):
        if b["type"] == "http.response.start":
            ud["status"] = b["status"]

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http", "path": sti,
             "raw_path": sti.encode(), "query_string": b"", "root_path": "", "client": ("1.2.3.4", 1), "server": ("x", 80),
             "headers": [(b"content-type", b"multipart/form-data; boundary=b"), *headers]}
    asyncio.run(m.app(scope, modtag, send))
    return ud.get("status"), len(laest)


def test_en_stor_fil_uden_login_afvises_foer_den_laeses(c):
    assert _raa([(b"content-length", b"9000000")], 40) == (401, 0)


def test_uden_laengde_stoppes_den_med_det_samme(c):
    status, laest = _raa([(b"transfer-encoding", b"chunked")], 100)
    assert laest <= 2 and status != 200


def test_en_falsk_cookie_er_ikke_et_login(c):
    assert _raa([(b"content-length", b"9000000"), (b"cookie", b"allergi_session=xyz")], 40) == (401, 0)


def test_smaa_ting_uden_login_gaar_igennem_som_foer(c):
    fremmed = TestClient(m.app)
    assert fremmed.post("/api/auth/login", json={"email": "x@example.dk", "password": "y"}).status_code == 401
    assert fremmed.get("/healthz").status_code == 200


def _foto(px):
    b = io.BytesIO()
    Image.effect_noise((px, px), 90).convert("RGB").save(b, "JPEG", quality=95)
    return b.getvalue()


def test_et_stort_billede_med_login(c):
    d = _foto(1600)
    assert len(d) > m.Vagt.LOFT_UDEN_LOGIN
    r = c.post(f"/api/products/{EAN}/foto?slags=front", files={"image": ("x.jpg", d, "image/jpeg")})
    assert r.status_code == 200, r.text


def test_hoejst_to_billeder_pakkes_ud_ad_gangen(c, monkeypatch):
    inde, top, laas, aegte = [0], [0], threading.Lock(), m._gem_filer

    def taeller(*a):
        with laas:
            inde[0] += 1
            top[0] = max(top[0], inde[0])
        time.sleep(0.05)
        try:
            return aegte(*a)
        finally:
            with laas:
                inde[0] -= 1

    monkeypatch.setattr(m, "_gem_filer", taeller)
    d, koder = _foto(200), []
    T = [threading.Thread(target=lambda: koder.append(c.post(
        f"/api/products/{EAN}/foto?slags=front", files={"image": ("x.jpg", d, "image/jpeg")}).status_code)) for _ in range(6)]
    [t.start() for t in T]
    [t.join() for t in T]
    assert koder == [200] * 6 and top[0] == 2


def test_er_der_optaget_siges_det_og_pladsen_gives_tilbage(c, monkeypatch):
    monkeypatch.setattr(m, "billedplads", lambda: ocr.billedplads(0.05))
    with ocr.billedplads(), ocr.billedplads():
        r = c.post(f"/api/products/{EAN}/foto?slags=front", files={"image": ("x.jpg", _foto(100), "image/jpeg")})
        assert r.status_code == 503 and "Prøv igen" in r.json()["detail"]
    for _ in range(3):
        assert c.post(f"/api/products/{EAN}/foto?slags=front", files={"image": ("x.jpg", b"ikke et billede", "image/jpeg")}).status_code == 400
    with ocr.billedplads(0.05), ocr.billedplads(0.05):
        pass


def test_en_langsom_laesning_faar_ikke_et_billede_til_at_vente(c):
    with ocr.billedplads(pladser=ocr._LAESER):
        t = time.monotonic()
        assert c.post(f"/api/products/{EAN}/foto?slags=front", files={"image": ("x.jpg", _foto(100), "image/jpeg")}).status_code == 200
        assert time.monotonic() - t < 5


def _koe(pladser):
    return ocr._KOER[id(pladser)]


def test_er_der_lang_koe_svares_der_med_det_samme(c):
    """Ellers holdt de ventende alle trådene, og så svarede appen heller ikke på en scanning."""
    slip, klar = threading.Event(), []

    def vent():
        with ocr.billedplads():
            klar.append(1)
            slip.wait(20)

    def staa_i_koe():
        try:
            with ocr.billedplads(20):
                pass
        except TimeoutError:
            pass

    T = [threading.Thread(target=vent) for _ in range(2)] + [threading.Thread(target=staa_i_koe) for _ in range(6)]
    [t.start() for t in T]
    try:
        while len(klar) < 2 or _koe(ocr._PLADSER)._value:
            time.sleep(0.01)
        t = time.monotonic()
        r = c.post(f"/api/products/{EAN}/foto?slags=front", files={"image": ("x.jpg", _foto(100), "image/jpeg")})
        assert r.status_code == 503 and time.monotonic() - t < 3
    finally:
        slip.set()
        [t.join() for t in T]
    assert _koe(ocr._PLADSER)._value == 8 and ocr._PLADSER._value == 2


def test_en_koe_af_laesninger_holder_ikke_et_billede_ude(c):
    """Er læseren nede, tager hver læsning mange sekunder. Billederne skal gemmes imens."""
    koe = _koe(ocr._LAESER)
    taget = 0
    while koe.acquire(blocking=False):
        taget += 1
    try:
        with pytest.raises(TimeoutError), ocr.billedplads(1, ocr._LAESER):
            pass
        r = c.post(f"/api/products/{EAN}/foto?slags=front", files={"image": ("x.jpg", _foto(100), "image/jpeg")})
        assert r.status_code == 200, r.text
    finally:
        for _ in range(taget):
            koe.release()
    assert taget == 4


@pytest.mark.parametrize("slags,mode", [("RGB", 1), ("RGB", 6), ("L", 6), ("CMYK", 8)])
def test_et_drejet_billede_vender_rigtigt_og_siger_ikke_hvor_det_er_taget(tmp_path, monkeypatch, slags, mode):
    """Det gøres mindre før det drejes, og det må ikke koste drejningen. Stedet skal ikke med."""
    monkeypatch.setattr(m, "_billedmappe", lambda: tmp_path)
    img = Image.new("RGB", (4000, 3000), "white")
    img.paste("black", (0, 0, 2000, 1500))
    ex = Image.Exif()
    ex[0x0112] = mode
    ex.get_ifd(0x8825)[1] = "N"
    b = io.BytesIO()
    img.convert(slags).save(b, "JPEG", exif=ex)
    b.seek(0)
    m._gem_filer(UploadFile(b), EAN, "front")
    ud = Image.open(max(tmp_path.iterdir(), key=lambda f: f.stat().st_size))
    assert (ud.width > ud.height) is (mode == 1) and max(ud.size) == m.FOTO_MAX["front"]
    w, h = ud.size
    sort = [n for n, p in {"ov": (w // 4, h // 4), "oh": (3 * w // 4, h // 4), "nv": (w // 4, 3 * h // 4), "nh": (3 * w // 4, 3 * h // 4)}.items()
            if sum(ud.convert("RGB").getpixel(p)) < 100]
    assert sort == [{1: "ov", 6: "oh", 8: "nv"}[mode]] and not dict(ud.getexif())
