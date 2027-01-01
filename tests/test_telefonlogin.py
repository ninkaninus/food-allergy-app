"""Telefonens login (0.68.0). En rigtig nøgle og en rigtig underskrift; kun fingeren er opdigtet."""
import datetime as dt
import hashlib
import json

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.asymmetric import padding as pad
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

import app.main as m
from app import auth, cli, telefonlogin as t
from app.db import SessionLocal, default_household, init_db
from app.models import SessionToken, Telefonlogin, User

PW, NY = "korrekt-hest-batteri-haefteklamme", "en-helt-anden-laang-kode-88"
MOR, FAR, DAG = "tlf-mor@example.dk", "tlf-far@example.dk", "tlf-dag@example.dk"


def _c(vaert="testserver"):
    return TestClient(m.app, base_url=f"https://{vaert}")


def _ind(mail, pw=PW, c=None):
    c = c or _c()
    return c, c.post("/api/auth/login", json={"email": mail, "password": pw})


class Telefon:
    """Den del af en telefon, serveren ser."""
    def __init__(self, vaert="testserver", rs=False, taeller=0):
        self.k = rsa.generate_private_key(65537, 2048) if rs else ec.generate_private_key(ec.SECP256R1())
        self.rs, self.vaert, self.taeller, self.id = rs, vaert, taeller, hashlib.sha256(str(id(self)).encode()).digest()

    def _klient(self, type_, tal, fra=None, **mere):
        return json.dumps({"type": type_, "challenge": tal, "origin": fra or f"https://{self.vaert}", "crossOrigin": False, **mere}).encode()

    def _data(self, flag, ekstra=b""):
        return hashlib.sha256(self.vaert.encode()).digest() + bytes([flag]) + self.taeller.to_bytes(4, "big") + ekstra

    def ny(self, valg, flag=0x45, **k):
        cred = b"\0" * 16 + len(self.id).to_bytes(2, "big") + self.id + b"\xa0"
        spki = self.k.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        return {"id": t.b64(self.id), "klientdata": t.b64(self._klient("webauthn.create", valg["challenge"], **k)), "telefondata": t.b64(self._data(flag, cred)),
                "offentlig": t.b64(spki), "alg": t.RS256 if self.rs else t.ES256, "navn": "Prøvetelefon"}

    def svar(self, valg, flag=0x05, **k):
        if self.taeller:
            self.taeller += 1
        kl, da = self._klient("webauthn.get", valg["challenge"], **k), self._data(flag)
        d = da + hashlib.sha256(kl).digest()
        s = self.k.sign(d, pad.PKCS1v15(), hashes.SHA256()) if self.rs else self.k.sign(d, ec.ECDSA(hashes.SHA256()))
        return {"id": t.b64(self.id), "klientdata": t.b64(kl), "telefondata": t.b64(da), "underskrift": t.b64(s)}


def _slaa_til(c, tlf, pw=PW):
    r = c.post("/api/auth/telefoner/start", json={"password": pw})
    assert r.status_code == 200, r.text
    return c.post("/api/auth/telefoner", json=tlf.ny(r.json()))


@pytest.fixture(autouse=True)
def konti(monkeypatch):
    from app.auth import hash_password
    init_db()

    def ryd(db):
        for u in db.scalars(select(User).where(User.email.like("tlf-%"))).all():
            for x in (Telefonlogin, SessionToken):
                db.execute(delete(x).where(x.user_id == u.id))
            db.delete(u)
        db.commit()
    auth._FORSOEG.clear()
    with SessionLocal() as db:
        ryd(db)
        for mail, rolle in ((MOR, "admin"), (FAR, "admin"), (DAG, "contributor")):
            db.add(User(household_id=default_household(db).id, email=mail, name=mail[4:7], password_hash=hash_password(PW), role=rolle, ejer=mail == MOR))
        db.commit()
    yield
    auth._FORSOEG.clear()
    with SessionLocal() as db:
        ryd(db)


@pytest.mark.parametrize("rs", [False, True])
def test_hele_vejen_uden_at_skrive_noget(rs):
    c, _ = _ind(FAR)
    tlf = Telefon(rs=rs)
    assert _slaa_til(c, tlf).status_code == 200 and c.get("/api/auth/me").json()["telefonlogin"] is True
    ny = _c()
    valg = ny.post("/api/auth/telefon/start").json()
    assert valg["allowCredentials"] == [] and "tlf" not in json.dumps(valg), "før login siges intet om, hvem der har en konto"
    r = ny.post("/api/auth/telefon/ind", json=tlf.svar(valg))
    assert r.status_code == 200, r.text
    assert ny.get("/api/auth/me").json()["email"] == FAR
    assert c.get("/api/auth/telefoner").json()[0]["navn"] == "Prøvetelefon"


def test_adgangskoden_alene_er_ikke_nok_mere():
    c, _ = _ind(FAR)
    tlf = Telefon()
    _slaa_til(c, tlf)
    ny, r = _ind(FAR)
    assert r.status_code == 200 and set(r.json()) == {"telefon"} and "set-cookie" not in r.headers
    assert ny.get("/api/auth/me").json()["authenticated"] is False
    assert [k["id"] for k in r.json()["telefon"]["allowCredentials"]] == [t.b64(tlf.id)]
    assert ny.post("/api/auth/telefon/ind", json=tlf.svar(r.json()["telefon"])).status_code == 200
    assert _ind(FAR, "forkert-forkert-forkert")[1].status_code == 401
    # Uden om den rigtige adresse er det heller ikke nok.
    assert _ind(FAR, c=_c("192.168.1.9"))[1].status_code == 403


def test_et_svar_kan_kun_bruges_en_gang_og_kun_til_det_der_blev_spurgt_om():
    c, _ = _ind(FAR)
    tlf, fremmed = Telefon(), Telefon()
    _slaa_til(c, tlf)
    ny = _c()
    start = lambda: ny.post("/api/auth/telefon/start").json()  # noqa: E731
    svar = tlf.svar(start())
    assert ny.post("/api/auth/telefon/ind", json=svar).status_code == 200
    ny = _c()
    assert ny.post("/api/auth/telefon/ind", json=svar).status_code == 400, "optaget og afspillet igen"
    assert ny.post("/api/auth/telefon/ind", json=tlf.svar({"challenge": "x" * 43})).status_code == 400
    assert ny.post("/api/auth/telefon/ind", json=tlf.svar(start(), fra="https://testserver.ond.example")).status_code == 400
    assert ny.post("/api/auth/telefon/ind", json=tlf.svar(start(), fra="http://testserver")).status_code == 400
    assert ny.post("/api/auth/telefon/ind", json=tlf.svar(start(), crossOrigin=True)).status_code == 400
    assert ny.post("/api/auth/telefon/ind", json=tlf.svar(start(), flag=0x01)).status_code == 400, "kun rørt, ikke fingeraftryk"
    falsk = fremmed.svar(start()) | {"id": t.b64(tlf.id)}
    assert ny.post("/api/auth/telefon/ind", json=falsk).status_code == 401, "en anden nøgle"
    s = tlf.svar(start())
    assert ny.post("/api/auth/telefon/ind", json=s | {"telefondata": t.b64(tlf._data(0x1D))}).status_code == 401, "ændret bagefter"
    assert ny.post("/api/auth/telefon/ind", json=fremmed.svar(start())).status_code == 401
    # Et tal til at slå til kan ikke bruges til at logge ind.
    til = c.post("/api/auth/telefoner/start", json={"password": PW}).json()
    assert ny.post("/api/auth/telefon/ind", json=tlf.svar(til)).status_code == 400
    assert ny.get("/api/auth/me").json()["authenticated"] is False


def test_en_anden_kontos_telefon_er_ikke_andet_trin():
    c, _ = _ind(FAR)
    d, _ = _ind(DAG)
    fars, dags = Telefon(), Telefon()
    _slaa_til(c, fars)
    _slaa_til(d, dags)
    ny, r = _ind(FAR)
    assert ny.post("/api/auth/telefon/ind", json=dags.svar(r.json()["telefon"])).status_code == 401


def test_en_kopieret_noegle_opdages():
    c, _ = _ind(FAR)
    tlf = Telefon(taeller=5)
    _slaa_til(c, tlf)
    ny = _c()
    assert ny.post("/api/auth/telefon/ind", json=tlf.svar(ny.post("/api/auth/telefon/start").json())).status_code == 200
    tlf.taeller = 3
    assert _c().post("/api/auth/telefon/ind", json=tlf.svar(ny.post("/api/auth/telefon/start").json())).status_code == 401


def test_at_slaa_til_kraever_adgangskoden_og_sin_egen_telefon():
    c, _ = _ind(FAR)
    d, _ = _ind(DAG)
    assert c.post("/api/auth/telefoner/start", json={"password": "forkert"}).status_code == 400
    valg = c.post("/api/auth/telefoner/start", json={"password": PW}).json()
    assert d.post("/api/auth/telefoner", json=Telefon().ny(valg)).status_code == 400, "en andens"
    valg = c.post("/api/auth/telefoner/start", json={"password": PW}).json()
    assert c.post("/api/auth/telefoner", json=Telefon().ny(valg, flag=0x41)).status_code == 400, "uden fingeraftryk"
    assert _c().post("/api/auth/telefoner/start", json={"password": PW}).status_code == 401
    for _ in range(6):
        r = c.post("/api/auth/telefoner/start", json={"password": "forkert"}, headers={"cf-connecting-ip": "203.0.113.7"})
    assert r.status_code == 429
    # Fjernes kun af én selv.
    assert _slaa_til(c, Telefon()).status_code == 200
    n = c.get("/api/auth/telefoner").json()[0]["id"]
    fjern = lambda k, pw: k.request("DELETE", f"/api/auth/telefoner/{n}", json={"password": pw}).status_code  # noqa: E731
    fjern(d, PW)
    assert len(c.get("/api/auth/telefoner").json()) == 1
    assert fjern(c, "forkert") == 400 and len(c.get("/api/auth/telefoner").json()) == 1, "en lånt, åben telefon er ikke nok"
    assert fjern(c, PW) == 200
    assert c.get("/api/auth/telefoner").json() == [] and _ind(FAR)[0].get("/api/auth/me").json()["authenticated"]


def _nr(mail):
    with SessionLocal() as db:
        return db.scalar(select(User.id).where(User.email == mail))


def test_en_anden_i_familien_nulstiller():
    mor, _ = _ind(MOR)
    c, _ = _ind(FAR)
    tlf = Telefon()
    _slaa_til(c, tlf)
    assert {u["email"]: u["telefonlogin"] for u in mor.get("/api/auth/users").json() if u["email"].startswith("tlf-")} == {MOR: False, FAR: True, DAG: False}
    paa_vej = _c().post("/api/auth/telefon/start").json()
    assert mor.post(f"/api/auth/users/{_nr(FAR)}/adgangskode", json={"password": NY}).status_code == 200
    assert _c().post("/api/auth/telefon/ind", json=tlf.svar(paa_vej)).status_code == 401, "den gamle telefon er ude"
    assert c.get("/api/auth/me").json()["authenticated"] is False
    ny, r = _ind(FAR, NY)
    assert r.status_code == 200 and ny.get("/api/auth/me").json()["skal_vaelge"] is True
    # En administrator, der ikke ejer appen, kan ikke nulstille ejeren.
    assert ny.post("/api/auth/vaelg-adgangskode", json={"password": NY + "-min"}).status_code == 200
    assert ny.post(f"/api/auth/users/{_nr(MOR)}/adgangskode", json={"password": NY}).status_code == 403


def test_egen_ny_adgangskode_slaar_ikke_telefonens_login_fra():
    mor, _ = _ind(MOR)
    _slaa_til(mor, Telefon())
    sti = f"/api/auth/users/{_nr(MOR)}/adgangskode"
    assert mor.post(sti, json={"password": NY}).status_code == 400, "ellers kunne en lånt telefon skifte koden og give sig selv en nøgle"
    assert mor.post(sti, json={"password": NY, "nuvaerende": PW}).status_code == 200
    assert len(mor.get("/api/auth/telefoner").json()) == 1


def test_paa_serveren_kan_alle_nulstilles(monkeypatch, capsys):
    mor, _ = _ind(MOR)
    tlf = Telefon()
    _slaa_til(mor, tlf)
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: NY)
    cli.nulstil(" TLF-mor@example.dk ")
    assert "nulstillet" in capsys.readouterr().out
    assert mor.get("/api/auth/me").json()["authenticated"] is False
    c, r = _ind(MOR, NY)
    assert r.status_code == 200 and c.get("/api/auth/me").json()["skal_vaelge"] is True
    with pytest.raises(SystemExit):
        cli.nulstil("findes-ikke@example.dk")


def test_foraeldre_skal_have_det_naar_der_er_flere_familier(monkeypatch):
    mor, _ = _ind(MOR)
    d, _ = _ind(DAG)
    assert mor.get("/api/auth/users").status_code == 200 and mor.get("/api/auth/me").json()["mangler_telefonlogin"] is False
    monkeypatch.setattr(auth, "KRAEV_TELEFONLOGIN", True)
    assert mor.get("/api/auth/users").status_code == 403 and mor.get("/api/queue").status_code == 403
    assert mor.get("/api/auth/me").json()["mangler_telefonlogin"] is True and mor.get("/api/profiles").status_code == 200
    assert d.get("/api/auth/me").json()["mangler_telefonlogin"] is False
    assert _slaa_til(mor, Telefon()).status_code == 200
    assert mor.get("/api/auth/users").status_code == 200


def test_et_gammelt_tal_doer(monkeypatch):
    c, _ = _ind(FAR)
    tlf = Telefon()
    _slaa_til(c, tlf)
    valg = c.post("/api/auth/telefon/start").json()
    nu = t.time.monotonic()
    monkeypatch.setattr(t.time, "monotonic", lambda: nu + t.LEVETID + 1)
    assert _c().post("/api/auth/telefon/ind", json=tlf.svar(valg)).status_code == 400
    assert dt.datetime.now()


def test_en_fremmed_kan_ikke_skubbe_andres_login_ud():
    c, _ = _ind(FAR)
    tlf = Telefon()
    _slaa_til(c, tlf)
    ny, r = _ind(FAR)
    for _ in range(6000):
        t.udfordring("ind")
    assert ny.post("/api/auth/telefon/ind", json=tlf.svar(r.json()["telefon"])).status_code == 200
    tal = t.ub64(t.udfordring("ind"))
    for galt in (tal[:-1] + bytes([tal[-1] ^ 1]), b"\0" + tal[1:], tal[:29]):
        assert _c().post("/api/auth/telefon/ind", json=tlf.svar({"challenge": t.b64(galt)})).status_code == 400, "kun et tal, vi selv har lavet"


def test_en_side_paa_et_underdomaene_kan_ikke_bruge_noeglen():
    c, _ = _ind(FAR)
    tlf = Telefon()
    _slaa_til(c, tlf)
    ond = _c("ond.testserver")
    valg = ond.post("/api/auth/telefon/start").json()
    assert ond.post("/api/auth/telefon/ind", json=tlf.svar(valg, fra="https://ond.testserver")).status_code == 400
