"""
En admin kan give og fjerne en brugers rettigheder (0.43.0).
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

import app.main as m
from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.models import BeskedModtager, SessionToken, User, now

PW = "korrekt-hest-batteri-haefteklamme"
ROLLER = {"chef": "admin", "medchef": "admin", "far": "curator", "dagplejer": "contributor"}


def _login(navn):
    c = TestClient(m.app)
    return c, c.post("/api/auth/login", json={"email": f"rett-{navn}@example.dk", "password": PW}).status_code


@pytest.fixture
def som():
    init_db()
    ud = {"anonym": TestClient(m.app)}
    with SessionLocal() as db:
        for navn, rolle in ROLLER.items():
            u = db.scalar(select(User).where(User.email == f"rett-{navn}@example.dk"))
            if u is None:
                u = User(household_id=default_household(db).id, email=f"rett-{navn}@example.dk", name=navn, password_hash=hash_password(PW))
                db.add(u)
            u.role, u.active = rolle, True
        db.commit()
        ud["id"] = {n: db.scalar(select(User.id).where(User.email == f"rett-{n}@example.dk")) for n in ROLLER}
    for navn in ROLLER:
        ud[navn], kode = _login(navn)
        assert kode == 200
    yield ud
    with SessionLocal() as db:
        db.execute(delete(BeskedModtager).where(BeskedModtager.user_id.in_(ud["id"].values())))
        db.execute(delete(SessionToken).where(SessionToken.user_id.in_(ud["id"].values())))
        db.execute(delete(User).where(User.id.in_(ud["id"].values())))
        db.commit()


def _saet(som, hvem, paa, role):
    return som[hvem].post(f"/api/auth/users/{som['id'][paa]}/rettigheder", json={"role": role})


def _besked(uid):
    with SessionLocal() as db:
        db.add(BeskedModtager(user_id=uid, adresse=f"https://fcm.googleapis.com/rett{uid}", p256dh="p", auth="a",
                              created_at=now().replace(tzinfo=None)))
        db.commit()


def _har_besked(uid):
    with SessionLocal() as db:
        return db.scalar(select(BeskedModtager.id).where(BeskedModtager.user_id == uid)) is not None


def test_rettigheder_gaelder_med_det_samme_paa_det_login_der_er_aabent(som):
    d = som["dagplejer"]
    assert d.get("/api/queue").status_code == 403
    assert _saet(som, "chef", "dagplejer", "curator").json() == {"ok": True, "role": "curator", "active": True}
    assert d.get("/api/queue").status_code == 200 and d.get("/api/auth/users").status_code == 403
    assert _saet(som, "chef", "dagplejer", "admin").status_code == 200
    assert d.get("/api/auth/users").status_code == 200
    assert _saet(som, "chef", "dagplejer", "contributor").status_code == 200
    assert d.get("/api/queue").status_code == 403 and d.get("/api/auth/me").json()["authenticated"] is True


def test_ingen_adgang_lukker_alle_logins_men_sletter_intet(som):
    _besked(som["id"]["far"])
    anden, _ = _login("far")
    assert _saet(som, "chef", "far", "ingen").json()["active"] is False
    for c in (som["far"], anden):
        assert c.get("/api/auth/me").json() == {"authenticated": False}
    assert _login("far")[1] == 401 and not _har_besked(som["id"]["far"])
    far = next(u for u in som["chef"].get("/api/auth/users").json() if u["id"] == som["id"]["far"])
    assert far["active"] is False and far["name"] == "far"
    # Givet igen: kontoen virker, men de gamle logins gør ikke.
    assert _saet(som, "chef", "far", "curator").status_code == 200
    assert som["far"].get("/api/auth/me").json() == {"authenticated": False} and _login("far")[1] == 200


def test_en_hjaelper_faar_ikke_familiens_beskeder(som):
    _besked(som["id"]["far"])
    _saet(som, "chef", "far", "admin")
    assert _har_besked(som["id"]["far"])
    _saet(som, "chef", "far", "contributor")
    assert not _har_besked(som["id"]["far"])


@pytest.mark.parametrize("role", ["contributor", "curator", "admin", "ingen"])
def test_ingen_kan_aendre_sine_egne(som, role):
    assert _saet(som, "chef", "chef", role).status_code == 400
    assert som["chef"].get("/api/auth/users").status_code == 200


@pytest.mark.parametrize("hvem, kode", [("anonym", 401), ("dagplejer", 403), ("far", 403)])
def test_kun_en_administrator_kan(som, hvem, kode):
    for paa in ("far", "dagplejer", "chef"):
        assert _saet(som, hvem, paa, "admin").status_code == kode
        assert _saet(som, hvem, paa, "ingen").status_code == kode
    with SessionLocal() as db:
        assert {n: db.get(User, i).role for n, i in som["id"].items()} == ROLLER


def test_ukendt_rettighed_og_ukendt_bruger(som):
    for role in ("konge", "", "ADMIN", "ingen "):
        assert _saet(som, "chef", "far", role).status_code == 400
    assert som["chef"].post("/api/auth/users/999999/rettigheder", json={"role": "admin"}).status_code == 404


def test_den_der_er_fjernet_kan_ikke_give_det_tilbage(som):
    assert _saet(som, "chef", "medchef", "curator").status_code == 200
    r = _saet(som, "medchef", "medchef", "admin"), _saet(som, "medchef", "chef", "ingen")
    assert [x.status_code for x in r] == [403, 403]


@pytest.mark.parametrize("role, kode", [("curator", 403), ("ingen", 401)])
def test_det_en_fjernet_administrator_havde_i_gang_lykkes_ikke(som, monkeypatch, role, kode):
    """Prøven i require_admin er sket; så fjerner den anden hende, før hun når at gemme."""
    aegte = m._stadig_admin

    def imens(request, db, admin_id, ogsaa=None):
        monkeypatch.setattr(m, "_stadig_admin", aegte)
        assert _saet(som, "chef", "medchef", role).status_code == 200
        return aegte(request, db, admin_id, ogsaa)

    monkeypatch.setattr(m, "_stadig_admin", imens)
    assert _saet(som, "medchef", "chef", "ingen").status_code == kode
    assert som["chef"].get("/api/auth/users").status_code == 200


def test_eget_valg_af_kode_mens_adgangen_fjernes_giver_intet_login(som, monkeypatch):
    """Ellers lå der et login på den lukkede konto, som virkede igen, når den blev åbnet."""
    nul = som["chef"].post(f"/api/auth/users/{som['id']['far']}/adgangskode", json={"password": "midlertidig-kode-til-far"})
    assert nul.status_code == 200
    c = TestClient(m.app)
    assert c.post("/api/auth/login", json={"email": "rett-far@example.dk", "password": "midlertidig-kode-til-far"}).status_code == 200
    aegte = m.validate_new_password

    async def imens(pw):
        monkeypatch.setattr(m, "validate_new_password", aegte)
        assert _saet(som, "chef", "far", "ingen").status_code == 200

    monkeypatch.setattr(m, "validate_new_password", imens)
    try:
        assert c.post("/api/auth/vaelg-adgangskode", json={"password": "fars-helt-egen-lange-kode"}).status_code == 409
        assert _saet(som, "chef", "far", "curator").status_code == 200
        assert c.get("/api/auth/me").json() == {"authenticated": False}
    finally:
        with SessionLocal() as db:
            u = db.get(User, som["id"]["far"])
            u.password_hash, u.midlertidig_til = hash_password(PW), None
            db.commit()


@pytest.mark.parametrize("role", ["ingen", "contributor"])
def test_beskeder_slaaet_til_mens_adgangen_fjernes(som, monkeypatch, role):
    aegte = m.besked.gyldig

    def imens(p256dh, auth):
        monkeypatch.setattr(m.besked, "gyldig", aegte)
        assert _saet(som, "chef", "far", role).status_code == 200
        return True

    monkeypatch.setattr(m.besked, "gyldig", imens)
    r = som["far"].post("/api/besked", json={"adresse": "https://fcm.googleapis.com/x", "p256dh": "p", "auth": "a"})
    assert r.status_code == 403 and not _har_besked(som["id"]["far"])
