"""Det, telefonen skal kunne svare uden signal (0.48.0)."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import app.main as m
from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.models import User

PW, EAN, SAET = "korrekt-hest-batteri-haefteklamme", ["5700000000949", "5700000000956", "5700000000963"], {"maelkeprotein", "aeg"}


@pytest.fixture
def som():
    init_db()
    ud = {"anonym": TestClient(m.app)}
    with SessionLocal() as db:
        for navn, rolle in (("mor", "admin"), ("dagplejer", "contributor")):
            if db.scalar(select(User).where(User.email == f"kopi-{navn}@example.dk")) is None:
                db.add(User(household_id=default_household(db).id, email=f"kopi-{navn}@example.dk", name=navn, password_hash=hash_password(PW), role=rolle))
        db.commit()
    for navn in ("mor", "dagplejer"):
        ud[navn] = TestClient(m.app)
        assert ud[navn].post("/api/auth/login", json={"email": f"kopi-{navn}@example.dk", "password": PW}).status_code == 200
    p = ud["mor"].get("/api/profiles").json()[0]
    foer = {a["slug"]: a["active"] for a in p["allergens"]}
    saet = lambda s, til: ud["mor"].post(f"/api/profiles/{p['id']}/allergens", json={"slug": s, "active": til})      # noqa: E731
    for s in foer:
        saet(s, s in SAET)
    for e, navn, domme in zip(EAN, ("Majs", "Skyr", "Ny"), ({s: "free" for s in SAET}, {"maelkeprotein": "contains"}, {})):
        ud["mor"].post(f"/api/products/{e}/navn", json={"name": navn})
        if domme:
            ud["mor"].post(f"/api/products/{e}/confirm", json={"verdicts": domme, "ingredients_text": navn})
    yield ud
    for s, til in foer.items():
        saet(s, til)
    for e in EAN:
        ud["mor"].delete(f"/api/products/{e}")


def test_kopien_siger_det_samme_som_opslaget(som):
    for hvem in ("mor", "dagplejer"):
        r = som[hvem].get("/api/kopi")
        d, varer = r.json(), {v["ean"]: v for v in r.json()["varer"]}
        assert r.headers["cache-control"] == "no-store" and set(d["slugs"]) == SAET and d["hvem"] == f"kopi-{hvem}@example.dk"
        for e in EAN:
            assert varer[e]["status"] == som[hvem].get(f"/api/scan/{e}", params={"allergens": ",".join(SAET)}).json()["result"]
    assert [varer[e]["status"] for e in EAN] == ["safe", "unsafe", "unverified"] and varer[EAN[1]]["problemer"]


def test_kopien_foelger_med_naar_et_svar_tages_tilbage(som):
    som["mor"].post(f"/api/products/{EAN[0]}/confirm", json={"verdicts": {}, "fortryd": ["maelkeprotein"]})
    assert {v["ean"]: v["status"] for v in som["mor"].get("/api/kopi").json()["varer"]}[EAN[0]] == "unverified"


def test_kun_for_dem_der_er_logget_ind(som):
    """Den siger, hvad barnet ikke tåler, og hvad familien spiser."""
    assert som["anonym"].get("/api/kopi").status_code == 401


def test_listen_er_uden_loft_og_soegningen_har_stadig_sit(som):
    from app.models import Product
    with SessionLocal() as db:
        db.add_all([Product(ean=f"5790000{i:06d}", navn_manuelt=f"Vare {i}") for i in range(210)])
        db.commit()
    try:
        assert len(som["mor"].get("/api/kopi").json()["varer"]) >= 213
        assert len(som["mor"].get("/api/soeg", params={"limit": 9999, "allergens": "aeg"}).json()["varer"]) == 200
    finally:
        with SessionLocal() as db:
            for p in db.scalars(select(Product).where(Product.ean.like("5790000%"))):
                db.delete(p)
            db.commit()
