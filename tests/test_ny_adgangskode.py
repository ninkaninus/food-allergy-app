"""
En admin kan give en bruger en ny adgangskode (0.41.0).
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

import app.main as m
from app.auth import hash_password, verify_password
from app.db import SessionLocal, default_household, init_db
from app.models import BeskedModtager, SessionToken, User, now

GAMMEL, NY = "korrekt-hest-batteri-haefteklamme", "k7mw-p3xd-9qtr-h2vn"
ROLLER = {"chef": "admin", "far": "curator", "dagplejer": "contributor"}


def _mail(navn):
    return f"kode-{navn}@example.dk"


def _login(navn, kode):
    c = TestClient(m.app)
    return c, c.post("/api/auth/login", json={"email": _mail(navn), "password": kode}).status_code


@pytest.fixture
def som():
    init_db()
    ud = {"anonym": TestClient(m.app)}
    with SessionLocal() as db:
        for navn, rolle in ROLLER.items():
            u = db.scalar(select(User).where(User.email == _mail(navn)))
            if u is None:
                u = User(household_id=default_household(db).id, email=_mail(navn), name=navn, password_hash="", role=rolle)
                db.add(u)
            u.password_hash, u.source, u.active = hash_password(GAMMEL), "local", True
            u.midlertidig_til = None
        db.commit()
        ud["id"] = {n: db.scalar(select(User.id).where(User.email == _mail(n))) for n in ROLLER}
    for navn in ROLLER:
        ud[navn], kode = _login(navn, GAMMEL)
        assert kode == 200
    return ud


def _saet(c, uid, kode=NY):
    return c.post(f"/api/auth/users/{uid}/adgangskode", json={"password": kode})


def test_den_gamle_virker_ikke_mere_og_brugeren_er_logget_ud(som):
    with SessionLocal() as db:
        db.execute(delete(BeskedModtager))
        db.add(BeskedModtager(user_id=som["id"]["dagplejer"], adresse="https://fcm.googleapis.com/x", p256dh="p",
                              auth="a", created_at=now().replace(tzinfo=None)))
        db.commit()
    r = _saet(som["chef"], som["id"]["dagplejer"])
    assert r.status_code == 200 and r.json() == {"ok": True, "name": "dagplejer", "midlertidig_dage": 3} and NY not in r.text
    assert som["dagplejer"].get("/api/auth/me").json() == {"authenticated": False}
    assert _login("dagplejer", GAMMEL)[1] == 401 and _login("dagplejer", NY)[1] == 200
    assert som["far"].get("/api/auth/me").json()["authenticated"] is True, "kun hende"
    with SessionLocal() as db:
        assert not db.scalars(select(BeskedModtager)).all()
        u = db.get(User, som["id"]["dagplejer"])
        assert u.password_hash.startswith("$argon2id$") and u.role == "contributor", "kun koden er ændret"


@pytest.mark.parametrize("hvem,kode", [("anonym", 401), ("dagplejer", 403), ("far", 403)])
def test_kun_en_admin(som, hvem, kode):
    for maal in ("chef", "far", "dagplejer"):
        assert _saet(som[hvem], som["id"][maal]).status_code == kode
    assert _login("chef", GAMMEL)[1] == 200


def test_ens_egen_kode_men_man_bliver_paa_telefonen(som):
    anden, _ = _login("chef", GAMMEL)
    assert _saet(som["chef"], som["id"]["chef"]).status_code == 200
    assert som["chef"].get("/api/auth/me").json()["authenticated"] is True
    assert anden.get("/api/auth/me").json() == {"authenticated": False}


def test_samme_krav_som_til_en_ny_bruger(som, monkeypatch):
    assert _saet(som["chef"], som["id"]["far"], "for-kort").status_code == 400

    async def laekket(pw):
        return True

    monkeypatch.setattr("app.auth.password_is_reused", laekket)
    r = _saet(som["chef"], som["id"]["far"])
    assert r.status_code == 400 and "datalæk" in r.json()["detail"]
    assert _saet(som["chef"], som["id"]["far"], "x" * 201).status_code == 422
    assert som["far"].get("/api/auth/me").json()["authenticated"] is True, "intet er sket"


def test_ukendt_bruger_og_en_der_logger_ind_paa_en_anden_maade(som):
    assert _saet(som["chef"], 999_999).status_code == 404
    with SessionLocal() as db:
        db.get(User, som["id"]["far"]).source = "access"
        db.commit()
    assert _saet(som["chef"], som["id"]["far"]).status_code == 400


def test_et_login_med_den_gamle_midt_i_det_hele_bliver_ikke_til_noget(som, monkeypatch):
    """Adgangskoden tjekkes i et par hundrede millisekunder. Skiftes den imens, må
    det, der lige blev godkendt, ikke give et login bagefter."""
    def langsom(hash_, pw):
        ok = verify_password(hash_, pw)
        assert _saet(som["chef"], som["id"]["far"]).status_code == 200
        monkeypatch.setattr(m, "verify_password", verify_password)
        return ok

    monkeypatch.setattr(m, "verify_password", langsom)
    c, kode = _login("far", GAMMEL)
    assert kode == 401 and c.get("/api/auth/me").json() == {"authenticated": False}
    with SessionLocal() as db:
        assert not db.scalars(select(SessionToken).where(SessionToken.user_id == som["id"]["far"])).all()


# --- den midlertidige --------------------------------------------------------

EGEN = "min-helt-egen-lange-adgangskode"


def _vaelg(c, kode=EGEN):
    return c.post("/api/auth/vaelg-adgangskode", json={"password": kode})


def test_med_den_midlertidige_kan_man_kun_vaelge_sin_egen(som):
    _saet(som["chef"], som["id"]["far"])
    c, kode = _login("far", NY)
    assert kode == 200
    assert c.get("/api/auth/me").json() == {"authenticated": False, "skal_vaelge": True, "name": "far"}
    for metode, sti in (("get", "/api/queue"), ("get", "/api/profiles"), ("get", "/api/besked"), ("get", "/api/korpus"),
                        ("get", "/api/diagnostik"), ("post", "/api/auth/logout-alle")):
        assert getattr(c, metode)(sti).status_code == 401, sti
    assert c.post("/api/products/5700000000741/confirm", json={"verdicts": {"aeg": "free"}}).status_code == 401
    assert c.get("/api/scan/5700000000741").json()["gemt"] is False

    assert _vaelg(c, NY).status_code == 400, "den fra mailen kan ikke genbruges"
    assert _vaelg(c, "for-kort").status_code == 400
    anden, _ = _login("far", NY)
    assert _vaelg(c).status_code == 200
    assert c.get("/api/auth/me").json()["authenticated"] is True and c.get("/api/queue").status_code == 200
    assert "skal_vaelge" not in anden.get("/api/auth/me").json(), "den, der ellers havde mailen, er ude"
    assert _login("far", NY)[1] == 401 and _login("far", EGEN)[1] == 200
    assert _vaelg(c, "en-anden-lang-adgangskode").status_code == 400, "kun fra en midlertidig"
    assert _vaelg(som["anonym"]).status_code == 401


def test_den_midlertidige_udloeber(som):
    import datetime as dt
    _saet(som["chef"], som["id"]["far"])
    inde, _ = _login("far", NY)
    with SessionLocal() as db:
        u = db.get(User, som["id"]["far"])
        assert dt.timedelta(days=2.9) < u.midlertidig_til - now().replace(tzinfo=None) <= dt.timedelta(days=3)
        u.midlertidig_til = now().replace(tzinfo=None) - dt.timedelta(minutes=1)
        db.commit()
    assert _login("far", NY)[1] == 403 and _login("far", "forkert-adgangskode")[1] == 401
    assert _vaelg(inde).status_code == 409, "heller ikke fra en, der nåede ind"
    assert inde.get("/api/auth/me").json() == {"authenticated": False}, "og der er intet at vælge"


def test_en_ny_midlertidig_vinder_over_et_valg_der_er_i_gang(som, monkeypatch):
    _saet(som["chef"], som["id"]["far"])
    c, _ = _login("far", NY)
    aegte = m.validate_new_password

    async def imens(pw):
        monkeypatch.setattr(m, "validate_new_password", aegte)
        assert _saet(som["chef"], som["id"]["far"], "en-tredje-midlertidig-kode").status_code == 200

    monkeypatch.setattr(m, "validate_new_password", imens)
    assert _vaelg(c).status_code == 409
    assert _login("far", EGEN)[1] == 401 and _login("far", "en-tredje-midlertidig-kode")[1] == 200


def test_ens_egen_er_ikke_midlertidig(som):
    assert _saet(som["chef"], som["id"]["chef"]).json()["midlertidig_dage"] is None
    assert _login("chef", NY)[0].get("/api/auth/me").json()["authenticated"] is True


@pytest.mark.parametrize("hvad", ["samme", "en anden", "ny admin"])
def test_det_en_udelukket_admin_havde_i_gang_lykkes_ikke(som, monkeypatch, hvad):
    """En stjålet admin-telefon sender hele tiden noget. Lukkes den ude, mens
    adgangskoden slås op på nettet, må det sidste ikke gå igennem."""
    with SessionLocal() as db:
        db.get(User, som["id"]["far"]).role = "admin"
        db.commit()
    aegte = m.validate_new_password

    async def imens(pw):
        monkeypatch.setattr(m, "validate_new_password", aegte)
        assert _saet(som["chef"], som["id"]["far"], "chefens-nye-midlertidige-kode").status_code == 200

    monkeypatch.setattr(m, "validate_new_password", imens)
    try:
        if hvad == "ny admin":
            r = som["far"].post("/api/auth/users", json={
                "email": "tyv@example.dk", "name": "T", "password": NY, "role": "admin"})
        else:
            r = _saet(som["far"], som["id"]["far" if hvad == "samme" else "dagplejer"])
        assert r.status_code == 401
        assert _login("far", NY)[1] == 401 and _login("far", "chefens-nye-midlertidige-kode")[1] == 200
        assert _login("dagplejer", GAMMEL)[1] == 200
        with SessionLocal() as db:
            assert db.scalar(select(User).where(User.email == "tyv@example.dk")) is None
    finally:
        with SessionLocal() as db:
            db.get(User, som["id"]["far"]).role = "curator"
            db.commit()


@pytest.mark.parametrize("vej", ["egen nulstilling", "eget valg"])
def test_det_nye_login_gemmes_samtidig_med_at_de_gamle_slettes(som, monkeypatch, vej):
    """Gemmes der imellem de to, slipper låsen, og en nulstilling fra en anden admin
    kommer for tidligt til at slette det login, der laves lige efter."""
    if vej == "eget valg":
        _saet(som["chef"], som["id"]["far"])
        hvem = _login("far", NY)[0]
    else:
        hvem = som["chef"]
    set_ = []
    aegte = m.issue_session

    def login(db, user, ua):
        with SessionLocal() as anden:       # det, en anden forespørgsel ser lige nu
            set_.append(anden.scalar(select(SessionToken.id).where(SessionToken.user_id == user.id).limit(1)))
        return aegte(db, user, ua)

    monkeypatch.setattr(m, "issue_session", login)
    if vej == "eget valg":
        r = hvem.post("/api/auth/vaelg-adgangskode", json={"password": "min-helt-egen-lange-kode"})
    else:
        r = _saet(hvem, som["id"]["chef"], "chefens-egen-nye-lange-kode")
    assert r.status_code == 200 and set_ and set_[0] is not None, "sletningen var gemt for sig"
    assert hvem.get("/api/auth/me").json()["authenticated"] is True
