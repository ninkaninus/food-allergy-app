"""
Et login holder, så længe appen bliver brugt (0.37.0), men ikke for evigt.
"""
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import app.main as m
from app.auth import SESSION_DAYS, SESSION_MAX_DAYS, _hash_token, hash_password
from app.db import SessionLocal, default_household, init_db
from app.models import SessionToken, User, now

PW, MAIL = "korrekt-hest-batteri-haefteklamme", "varighed@example.dk"
DAG = dt.timedelta(days=1)


@pytest.fixture
def c():
    init_db()
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == MAIL))
        if u is None:
            u = User(household_id=default_household(db).id, email=MAIL, name="V",
                     password_hash=hash_password(PW), role="curator")
            db.add(u)
        u.active = True
        db.commit()
    c = TestClient(m.app)
    assert c.post("/api/auth/login", json={"email": MAIL, "password": PW}).status_code == 200
    return c


def _nu():
    return now().replace(tzinfo=None)


def _raekke(db, c):
    return db.scalar(select(SessionToken).where(SessionToken.token_hash == _hash_token(c.cookies["as_session"])))


def _saet(c, *, udloeber, login=None):
    with SessionLocal() as db:
        r = _raekke(db, c)
        r.expires_at = _nu() + udloeber
        if login is not None:
            r.created_at = _nu() - login
        db.commit()


def _tilbage(c):
    with SessionLocal() as db:
        return _raekke(db, c).expires_at - _nu()


def test_brug_skubber_udloebet_frem_baade_paa_serveren_og_i_telefonen(c):
    _saet(c, udloeber=2 * DAG, login=28 * DAG)
    token = c.cookies["as_session"]
    r = c.get("/api/auth/me")
    assert r.json()["authenticated"] is True
    assert _tilbage(c) > (SESSION_DAYS - 1) * DAG
    cookie = r.headers["set-cookie"]
    assert token in cookie and "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    alder = int(cookie.lower().split("max-age=")[1].split(";")[0])
    assert (SESSION_DAYS - 1) * 86400 < alder <= SESSION_DAYS * 86400


def test_hoejst_een_skrivning_i_doegnet(c):
    assert "set-cookie" not in c.get("/api/auth/me").headers, "lige logget ind"
    _saet(c, udloeber=(SESSION_DAYS - 2) * DAG)
    assert "set-cookie" in c.get("/api/auth/me").headers
    assert "set-cookie" not in c.get("/api/auth/me").headers


def test_aldrig_laengere_end_loftet_efter_login(c):
    _saet(c, udloeber=2 * DAG, login=(SESSION_MAX_DAYS - 5) * DAG)
    c.get("/api/auth/me")
    assert 4 * DAG < _tilbage(c) <= 5 * DAG
    _saet(c, udloeber=2 * DAG, login=(SESSION_MAX_DAYS + 5) * DAG)
    foer = _tilbage(c)
    assert "set-cookie" not in c.get("/api/auth/me").headers
    assert _tilbage(c) <= foer, "loftet må heller ikke FORKORTE eller forlænge noget bagefter"


def test_et_udloebet_login_kan_ikke_fornys(c):
    _saet(c, udloeber=-dt.timedelta(minutes=1))
    r = c.get("/api/auth/me")
    assert r.json() == {"authenticated": False} and "set-cookie" not in r.headers
    assert _tilbage(c) < dt.timedelta(0)


def test_logget_ud_eller_lukket_konto_fornys_ikke(c):
    _saet(c, udloeber=2 * DAG)
    token = c.cookies["as_session"]
    with SessionLocal() as db:
        db.scalar(select(User).where(User.email == MAIL)).active = False
        db.commit()
    assert "set-cookie" not in c.get("/api/auth/me").headers
    assert _tilbage(c) < 3 * DAG
    c.post("/api/auth/logout")
    ny = TestClient(m.app, cookies={"as_session": token})
    assert ny.get("/api/auth/me").json() == {"authenticated": False}


def test_udloebne_login_ryddes_op_ved_naeste_login(c):
    _saet(c, udloeber=-DAG)
    gammel = _hash_token(c.cookies["as_session"])
    andet = TestClient(m.app)
    assert andet.post("/api/auth/login", json={"email": MAIL, "password": PW}).status_code == 200
    with SessionLocal() as db:
        assert db.scalar(select(SessionToken).where(SessionToken.token_hash == gammel)) is None
        assert _raekke(db, andet) is not None


def test_en_fremmed_faar_ingen_cookie():
    r = TestClient(m.app).get("/api/auth/me")
    assert r.json() == {"authenticated": False} and "set-cookie" not in r.headers


def test_cookien_har_secure_naar_driften_siger_det(c, monkeypatch):
    monkeypatch.setenv("COOKIE_SECURE", "1")
    _saet(c, udloeber=2 * DAG)
    assert "Secure" in c.get("/api/auth/me").headers["set-cookie"]
    assert "Secure" in c.post("/api/auth/login", json={"email": MAIL, "password": PW}).headers["set-cookie"]


def test_svaret_maa_ikke_gemmes_af_nogen(c):
    assert c.get("/api/auth/me").headers["cache-control"] == "no-store"


def test_fornyelsen_ser_selv_efter_udloeb_ejer_og_logout(c):
    from app.auth import forny_session, revoke_session
    raa = c.cookies["as_session"]
    with SessionLocal() as db:
        mig = db.scalar(select(User).where(User.email == MAIL))
        anden = db.scalar(select(User).where(User.email != MAIL)) or User(id=-1)
        _saet(c, udloeber=2 * DAG)
        assert forny_session(db, raa, anden) is None, "en andens cookie"
        _saet(c, udloeber=-DAG)
        db.expire_all()
        assert forny_session(db, raa, mig) is None, "udløbet"
        revoke_session(db, raa)
        assert forny_session(db, raa, mig) is None and forny_session(db, None, mig) is None


def test_et_nyt_login_slutter_det_forrige_paa_samme_telefon(c):
    gammel = c.cookies["as_session"]
    assert c.post("/api/auth/login", json={"email": MAIL, "password": PW}).status_code == 200
    assert c.get("/api/auth/me").json()["authenticated"] is True
    assert TestClient(m.app, cookies={"as_session": gammel}).get("/api/auth/me").json() == {"authenticated": False}


def test_log_ud_alle_steder_er_kun_mine_egne(c):
    andre = TestClient(m.app)
    with SessionLocal() as db:
        if not db.scalar(select(User).where(User.email == "anden-varighed@example.dk")):
            db.add(User(household_id=default_household(db).id, email="anden-varighed@example.dk", name="A",
                        password_hash=hash_password(PW), role="contributor"))
            db.commit()
    assert andre.post("/api/auth/login", json={"email": "anden-varighed@example.dk", "password": PW}).status_code == 200
    vaek = TestClient(m.app)
    vaek.post("/api/auth/login", json={"email": MAIL, "password": PW})
    assert TestClient(m.app).post("/api/auth/logout-alle").status_code == 401
    r = c.post("/api/auth/logout-alle")
    assert r.status_code == 200 and r.json()["antal"] >= 2
    for k in (c, vaek):
        assert k.get("/api/auth/me").json() == {"authenticated": False}
    assert andre.get("/api/auth/me").json()["authenticated"] is True
