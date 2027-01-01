"""Et billede, der har ventet på telefonen, må ikke blive gemt to gange (0.46.0)."""
import datetime as dt
import io
import threading

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select

import app.main as m
from app.auth import hash_password
from app.db import SessionLocal, default_household, engine, init_db
from app.models import ProductPhoto, User, Verdict

PW, EAN, N = "korrekt-hest-batteri-haefteklamme", "5700000000932", "abcdefgh23456789"


@pytest.fixture
def som():
    init_db()
    ud = {}
    with SessionLocal() as db:
        for navn, rolle in (("mor", "admin"), ("dagplejer", "contributor")):
            if db.scalar(select(User).where(User.email == f"noegle-{navn}@example.dk")) is None:
                db.add(User(household_id=default_household(db).id, email=f"noegle-{navn}@example.dk", name=navn, password_hash=hash_password(PW), role=rolle))
        db.commit()
    for navn in ("mor", "dagplejer"):
        ud[navn] = TestClient(m.app)
        assert ud[navn].post("/api/auth/login", json={"email": f"noegle-{navn}@example.dk", "password": PW}).status_code == 200
    yield ud
    ud["mor"].delete(f"/api/products/{EAN}")


def _send(c, slags="deklaration", **q):
    b = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(b, "JPEG")
    return c.post(f"/api/products/{EAN}/foto", params={"slags": slags, **q}, files={"image": ("x.jpg", b.getvalue(), "image/jpeg")})


def _antal():
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(ProductPhoto).where(ProductPhoto.product_ean == EAN))


def test_samme_noegle_er_samme_billede(som):
    a, b = _send(som["dagplejer"], noegle=N), _send(som["dagplejer"], noegle=N)
    assert a.json()["foto_id"] == b.json()["foto_id"] and _antal() == 1 and b.json()["fotos"]


def test_en_andens_noegle_en_anden_slags_og_ingen_noegle_er_nye_billeder(som):
    _send(som["dagplejer"], noegle=N), _send(som["mor"], noegle=N), _send(som["dagplejer"], "front", noegle=N)
    assert _antal() == 3
    _send(som["mor"]), _send(som["mor"])
    assert _antal() == 5


def test_det_huskes_hvornaar_billedet_blev_taget(som):
    """Ellers var et gammelt billede, der havde ventet, det nyeste."""
    _send(som["mor"], noegle=N, alder=3600)
    nyt = _send(som["mor"]).json()["foto_id"]
    gammelt = _send(som["mor"], noegle=N + "x", alder=10**9).json()["foto_id"]
    with SessionLocal() as db:
        tid = {f.id: f.taget_at for f in db.scalars(select(ProductPhoto).where(ProductPhoto.product_ean == EAN))}
    assert max(tid, key=tid.get) == nyt and (tid[nyt] - tid[gammelt]).days in (13, 14)


@pytest.mark.parametrize("q", [{"noegle": "../../x"}, {"noegle": "kort"}, {"alder": -5}])
def test_forkerte_vaerdier_afvises(som, q):
    assert _send(som["mor"], **q).status_code == 422 and _antal() == 0


def test_uden_login_gemmes_intet(som):
    assert _send(TestClient(m.app), noegle=N).status_code == 401


def _alt_fri(c):
    slugs = [a["slug"] for a in c.get("/api/profiles").json()[0]["allergens"] if a["active"]]
    r = c.post(f"/api/products/{EAN}/confirm", json={"verdicts": {s: "free" for s in slugs}, "ingredients_text": "Majs"})
    return slugs, r.json()


@pytest.fixture
def med_allergi(som):
    p = som["mor"].get("/api/profiles").json()[0]
    foer = {a["slug"]: a["active"] for a in p["allergens"]}
    som["mor"].post(f"/api/profiles/{p['id']}/allergens", json={"slug": "maelkeprotein", "active": True})
    yield som
    som["mor"].post(f"/api/profiles/{p['id']}/allergens", json={"slug": "maelkeprotein", "active": foer["maelkeprotein"]})


@pytest.mark.parametrize("alder", [0, 7200])
def test_et_billede_der_ventede_mens_varen_blev_svaret_skal_ses(med_allergi, alder):
    """Taget kl. 10 uden signal, svaret »fri« kl. 12, sendt kl. 13: det kan nævne mælk, og ingen har set det."""
    mor = med_allergi["mor"]
    slugs, _ = _alt_fri(mor)
    assert EAN not in {v["ean"] for v in mor.get("/api/queue").json() if v["mangler"] != "navn"}
    with SessionLocal() as db:           # svaret blev givet for et minut siden
        for v in db.scalars(select(Verdict).where(Verdict.product_ean == EAN)):
            v.decided_at -= dt.timedelta(minutes=1)
        db.commit()
    _send(med_allergi["dagplejer"], noegle=N, alder=alder)
    assert mor.get(f"/api/scan/{EAN}", params={"allergens": ",".join(slugs)}).json()["hos_jer"]["nyt_foto"]
    assert EAN in {v["ean"] for v in mor.get("/api/queue").json()}


def test_gem_svarer_med_den_farve_varen_har(med_allergi):
    mor = med_allergi["mor"]
    assert _alt_fri(mor)[1]["result"] == "safe"
    r = mor.post(f"/api/products/{EAN}/confirm", json={"verdicts": {"maelkeprotein": "contains"}}).json()
    assert r["result"] == "unsafe"
    # Et gammelt panel sender »fri« med tilbage: sprunget over, og farven er stadig rød
    assert mor.post(f"/api/products/{EAN}/confirm", json={"verdicts": {"maelkeprotein": "free"}, "stod": {"maelkeprotein": "free"}}).json()["result"] == "unsafe"


@pytest.mark.skipif(engine.dialect.name == "sqlite", reason="SQLite kan ikke låse en række; driften er Postgres")
def test_to_faner_sender_det_samme_paa_en_gang(som):
    _send(som["dagplejer"])
    for i in range(6):
        ud, b = [], threading.Barrier(2)
        T = [threading.Thread(target=lambda: (b.wait(), ud.append(_send(som["dagplejer"], noegle=f"samtidig{i}").json()["foto_id"]))) for _ in range(2)]
        [t.start() for t in T], [t.join() for t in T]
        assert len(set(ud)) == 1
    assert _antal() == 7
    with SessionLocal() as db:
        filer = set(db.scalars(select(ProductPhoto.fil).where(ProductPhoto.product_ean == EAN)))
    assert len([f for f in m._billedmappe().glob(f"*{EAN}*") if f.name in filer]) == 7
