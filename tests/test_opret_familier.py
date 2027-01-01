"""Opret en familie, inviter hendes hjælper, og slet det hele igen (0.66.0)."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

import app.main as m
from app.db import SessionLocal, default_household
from app.models import (Allergen, Household, Invitation, Medlem, Person, PersonValg, Product, ProductPhoto, Profile, ProfileAllergen,
                        ReviewItem, SessionToken, Svarlog, Telefonlogin, User, Verdict)

from test_familier import to  # noqa: F401
from test_gentjek import EAN, PW, som  # noqa: F401
from test_personer import M, hus  # noqa: F401

AE, NYKODE = "aeg", "en-helt-anden-laang-kode-77"
DAG = "gentjek-dagplejer@example.dk"


@pytest.fixture
def aaben(to, monkeypatch):  # noqa: F811
    monkeypatch.setattr(m, "FLERE_FAMILIER", True)
    from app.auth import hash_password

    def nulstil():
        with SessionLocal() as db:
            db.execute(delete(Medlem))
            db.execute(delete(Invitation))
            db.execute(delete(PersonValg))
            u = db.scalar(select(User).where(User.email == DAG))
            u.household_id, u.password_hash, u.active, u.role = default_household(db).id, hash_password(PW), True, "contributor"
            db.commit()
    nulstil()
    yield to
    nulstil()


def _ind(email, pw):
    c = TestClient(m.app)
    r = c.post("/api/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return c


def _link(c, role="contributor", navn="Til nogen"):
    r = c.post("/api/familie/invitationer", json={"navn": navn, "role": role})
    assert r.status_code == 200, r.text
    return r.json()["noegle"]


def _ny(noegle, email, pw=NYKODE, name="Ny"):
    c = TestClient(m.app)
    return c, c.post("/api/invitation/ny-konto", json={"noegle": noegle, "email": email, "name": name, "password": pw})


def _sig_ja(to_):
    assert to_["dagplejer"].post("/api/invitation/ja", json={"noegle": _link(to_["nabo"]), "password": NYKODE, "nuvaerende": PW}).status_code == 200


@pytest.fixture(autouse=True)
def _ryd_konti():
    from app import auth
    auth._FORSOEG.clear()
    yield
    auth._FORSOEG.clear()
    with SessionLocal() as db:
        for u in db.scalars(select(User).where(User.email.like("inv-%"))).all():
            db.execute(delete(SessionToken).where(SessionToken.user_id == u.id))
            db.delete(u)
        db.commit()


def test_inviter_til_sin_egen_familie_er_altid_aabent(to):  # noqa: F811
    assert m.FLERE_FAMILIER is False, "en opdatering må aldrig åbne for flere familier"
    n = _link(to["mor"], "curator", "Farfar")
    for c, kode in ((to["far"], 403), (to["dagplejer"], 403), (to["anonym"], 401)):
        assert c.post("/api/familie/invitationer", json={"navn": "x", "role": "contributor"}).status_code == kode
    d = to["anonym"].post("/api/invitation/se", json={"noegle": n}).json()
    assert (d["role"], d["navn"], d["kan_sige_ja"]) == ("curator", "Farfar", False)
    assert [(i["navn"], i["role"]) for i in to["mor"].get("/api/familie").json()["invitationer"]] == [("Farfar", "curator")]
    assert n not in to["mor"].get("/api/familie").text, "linket vises kun én gang"
    # Mailprogrammer åbner tit et link, før mennesket gør. At se det bruger det aldrig op.
    assert {to["anonym"].post("/api/invitation/se", json={"noegle": n}).status_code for _ in range(12)} == {200}
    assert to["anonym"].get("/").status_code == 200
    assert _ny(n, "inv-farfar@example.dk", "kort")[1].status_code == 400
    c, r = _ny(n, " Inv-Farfar@example.dk ")
    assert r.status_code == 200, r.text
    assert c.get("/api/auth/me").json() | {} and (c.get("/api/auth/me").json()["role"], c.get("/api/auth/me").json()["ejer"]) == ("curator", False)
    assert c.get("/api/personer").json()["slugs"] == [M], "samme familie"
    assert _ny(n, "inv-to@example.dk")[1].status_code == 404, "kun én gang"
    assert to["mor"].get("/api/familie").json()["invitationer"] == []


def test_et_link_kan_ikke_gaettes_genbruges_eller_bruges_for_sent(to):  # noqa: F811
    with SessionLocal() as db:
        n = _link(to["mor"])
        i = db.scalar(select(Invitation))
        assert n not in (i.noegle, i.navn) and len(i.noegle) == 64
        i.udloeber = dt.datetime(2020, 1, 1)
        db.commit()
    assert _ny(n, "inv-sen@example.dk")[1].status_code == 404
    n = _link(to["mor"])
    nr = to["mor"].get("/api/familie").json()["invitationer"][0]["id"]
    to["nabo"].delete(f"/api/familie/invitationer/{nr}")
    assert to["anonym"].post("/api/invitation/se", json={"noegle": n}).status_code == 200, "en anden familie kan ikke trække den tilbage"
    to["mor"].delete(f"/api/familie/invitationer/{nr}")
    svar = [to["anonym"].post("/api/invitation/se", json={"noegle": "x" * 43}, headers={"cf-connecting-ip": "203.0.113.9"}).status_code for _ in range(7)]
    assert svar[0] == 404 and svar[-1] == 429


def test_en_mail_med_konto_kan_ikke_overtages(to):  # noqa: F811
    n = _link(to["mor"], "admin")
    r = _ny(n, "gentjek-far@example.dk")[1]
    assert r.status_code == 409
    assert to["far"].get("/api/auth/me").json()["role"] == "curator" and to["anonym"].post("/api/invitation/se", json={"noegle": n}).status_code == 200


def test_ny_familie_kun_af_ejeren_og_kun_naar_der_er_aabent(to, monkeypatch):  # noqa: F811
    ny = {"navn": "Familien Ny", "foraelder": "Bo"}
    assert to["mor"].post("/api/familier", json=ny).status_code == 403
    monkeypatch.setattr(m, "FLERE_FAMILIER", True)
    for c, kode in ((to["nabo"], 403), (to["far"], 403), (to["dagplejer"], 403), (to["anonym"], 401)):
        assert c.post("/api/familier", json=ny).status_code == kode
    d = to["mor"].post("/api/familier", json=ny).json()
    # Løb den ud, laves en ny, og den gamle dør.
    n = to["mor"].post(f"/api/familier/{d['id']}/invitation").json()["noegle"]
    assert _ny(d["noegle"], "inv-bo@example.dk")[1].status_code == 404
    monkeypatch.setattr(m, "FLERE_FAMILIER", False)
    assert _ny(n, "inv-bo@example.dk")[1].status_code == 403, "lukkes der, virker linket heller ikke"
    monkeypatch.setattr(m, "FLERE_FAMILIER", True)
    c, r = _ny(n, "inv-bo@example.dk", name="Bo")
    assert r.status_code == 200, r.text
    p = c.get("/api/profiles").json()[0]
    assert len(p["allergens"]) == len(m.RULES.allergens) and not any(a["active"] for a in p["allergens"])
    assert c.get("/api/auth/me").json()["ejer"] is False and [u["name"] for u in c.get("/api/auth/users").json()] == ["Bo"]
    f = {x["navn"]: x for x in to["mor"].get("/api/familier").json()["familier"]}["Familien Ny"]
    assert set(f) == {"id", "navn", "konti", "din", "siden"} and f["konti"] == 1
    # Nu er den deres egen: ejeren kan hverken slette den eller lukke sig selv ind.
    assert to["mor"].delete(f"/api/familier/{d['id']}").status_code == 409 and to["mor"].post(f"/api/familier/{d['id']}/invitation").status_code == 409
    assert c.request("DELETE", "/api/familie", json={"navn": "forkert"}).status_code == 400
    assert c.request("DELETE", "/api/familie", json={"navn": "familien ny"}).status_code == 200
    assert c.get("/api/profiles").status_code == 401
    d = to["mor"].post("/api/familier", json=ny).json()
    assert to["mor"].delete(f"/api/familier/{d['id']}").status_code == 200
    assert "Familien Ny" not in to["mor"].get("/api/familier").text


def test_hjaelperen_siger_selv_ja_og_kun_med_sin_egen_kode(aaben):
    c, n = aaben["dagplejer"], _link(aaben["nabo"])
    d = c.post("/api/invitation/se", json={"noegle": n}).json()
    assert d["kan_sige_ja"] and d["skal_vaelge_kode"] and not d["allerede"]
    assert len(c.get("/api/personer").json()["personer"]) == 1, "at se den er ikke et ja"
    assert aaben["far"].post("/api/invitation/ja", json={"noegle": n, "password": NYKODE, "nuvaerende": PW}).status_code in (409, 428)
    # Mor lavede hendes kode og kunne logge ind som hende. Så først en, kun hun kender.
    assert c.post("/api/invitation/ja", json={"noegle": n}).status_code == 428
    assert c.post("/api/invitation/ja", json={"noegle": n, "password": PW, "nuvaerende": PW}).status_code == 400
    assert c.post("/api/invitation/ja", json={"noegle": n, "password": NYKODE, "nuvaerende": "forkert"}).status_code == 400, "en lånt, åben telefon er ikke nok"
    # Den, der lavede kontoen, kan også have slået sin egen telefon til på den.
    with SessionLocal() as db:
        nr = db.scalar(select(User.id).where(User.email == DAG))
        db.add(Telefonlogin(user_id=nr, nummer="x" * 30, offentlig="x", alg=-7, rp_id="et-andet-sted", navn="Mors telefon"))
        db.commit()
    assert c.post("/api/invitation/ja", json={"noegle": n, "password": NYKODE, "nuvaerende": PW}).status_code == 200
    assert len(c.get("/api/personer").json()["personer"]) == 2 and c.get("/api/auth/telefoner").json() == []
    assert c.post("/api/invitation/ja", json={"noegle": _link(aaben["nabo"]), "password": NYKODE + "-igen", "nuvaerende": NYKODE}).status_code == 409, "allerede med"
    # Som mere end hjælper: nej. Den, der må svare, hører til ét sted.
    assert aaben["nabohjaelp"].post("/api/invitation/ja", json={"noegle": _link(aaben["mor"], "curator"), "password": NYKODE + "x", "nuvaerende": PW}).status_code == 409


def test_familien_ser_sin_faelles_hjaelper_og_kan_fjerne_hende(aaben):
    _sig_ja(aaben)
    d = aaben["nabo"].get("/api/familie").json()
    assert [h["email"] for h in d["hjaelpere"]] == [DAG] and set(d["hjaelpere"][0]) == {"id", "name", "email", "afventer", "telefonlogin"}
    with SessionLocal() as db:
        foerste = default_household(db).name
    assert foerste not in aaben["nabo"].get("/api/familie").text, "hvem hun ellers hjælper, er ikke deres sag"
    h = d["hjaelpere"][0]["id"]
    assert aaben["mor"].delete(f"/api/familie/hjaelpere/{h}").status_code == 404
    assert aaben["nabo"].delete(f"/api/familie/hjaelpere/{h}").status_code == 200
    assert aaben["dagplejer"].get("/api/personer").status_code == 401
    assert len(_ind(DAG, NYKODE).get("/api/personer").json()["personer"]) == 1


def test_hjaelperen_kan_selv_stoppe(aaben):
    _sig_ja(aaben)
    c = aaben["dagplejer"]
    ude = next(p["id"] for p in c.get("/api/personer").json()["personer"] if p["id"] < 0)
    assert c.post("/api/personer/valg", json={"valgte": [ude]}).status_code == 200
    with SessionLocal() as db:
        hjemme = default_household(db).id
    assert c.delete(f"/api/mine-familier/{hjemme}").status_code == 404 and c.delete("/api/mine-familier/0").status_code == 404
    assert aaben["nabohjaelp"].delete(f"/api/mine-familier/{-ude}").status_code == 404, "kun sig selv"
    anden_telefon = _ind(DAG, NYKODE)
    assert c.delete(f"/api/mine-familier/{-ude}").status_code == 200
    assert anden_telefon.get("/api/personer").status_code == 401, "barnet skal også væk dér"
    assert [(p["id"], p["valgt"]) for p in c.get("/api/personer").json()["personer"]] == [(0, True)]
    assert aaben["nabo"].get("/api/familie").json()["hjaelpere"] == []


def _id(email):
    with SessionLocal() as db:
        return db.scalar(select(User.id).where(User.email == email))


def test_ejer_af_appen_er_en_rettighed_for_sig(to):  # noqa: F811
    c, r = _ny(_link(to["mor"], "admin"), "inv-admin@example.dk", name="Admin")
    assert r.status_code == 200
    ny, mor = _id("inv-admin@example.dk"), _id("gentjek-mor@example.dk")
    ret = lambda k, u, role: k.post(f"/api/auth/users/{u}/rettigheder", json={"role": role}).status_code  # noqa: E731
    # Familiens administrator styrer familien, men ikke appen og ikke den, der ejer den.
    assert c.get("/api/auth/me").json()["ejer"] is False and c.delete(f"/api/products/{EAN}").status_code == 403
    assert ret(c, _id("gentjek-far@example.dk"), "contributor") == 200 and ret(c, _id("gentjek-far@example.dk"), "curator") == 200
    assert ret(c, mor, "ingen") == 403 and ret(c, _id("gentjek-far@example.dk"), "ejer") == 403
    assert c.post(f"/api/auth/users/{mor}/adgangskode", json={"password": NYKODE + "-2"}).status_code == 403, "ellers var det en vej til at blive ejer"
    assert {u["name"]: u["ejer"] for u in c.get("/api/auth/users").json()}["mor"] is True
    # Ejeren kan give den og tage den igen.
    assert ret(to["mor"], ny, "ejer") == 200 and c.get("/api/auth/me").json()["ejer"] is True
    assert ret(to["mor"], ny, "admin") == 200 and c.get("/api/auth/me").json()["ejer"] is False
    # En administrator i en anden familie bliver aldrig ejer.
    assert to["nabo"].post(f"/api/auth/users/{_id('fam-nabohjaelp@example.dk')}/rettigheder", json={"role": "ejer"}).status_code == 403


def test_slet_familien_og_kun_den(aaben):
    _sig_ja(aaben)
    # Hendes konto er oprettet hos naboen, og hun har valgt naboens barn fra. Det må ikke ramme vores bagefter.
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == DAG))
        u.household_id = db.scalar(select(User.household_id).where(User.email == "fam-nabo@example.dk"))
        db.execute(delete(Medlem))
        db.add(Medlem(user_id=u.id, household_id=default_household(db).id))
        db.commit()
        vores = -default_household(db).id
    assert aaben["dagplejer"].post("/api/personer/valg", json={"valgte": [vores]}).status_code == 200
    aaben["nabo"].post("/api/personer", json={"navn": "To", "allergener": {"soja": "strict"}, "delt": True})
    aaben["nabo"].post(f"/api/products/{EAN}/confirm", json={"verdicts": {AE: "free"}})
    aaben["mor"].post(f"/api/products/{EAN}/confirm", json={"verdicts": {M: "free"}})
    with SessionLocal() as db:
        nabo = db.scalar(select(User).where(User.email == "fam-nabo@example.dk"))
        hh = nabo.household_id
        navn = db.get(Household, hh).name
        db.add(ProductPhoto(household_id=hh, product_ean=EAN, slags="front", fil="fam-slet.jpg", taget_af="nabo", taget_af_user_id=nabo.id))
        db.commit()
    assert aaben["mor"].request("DELETE", "/api/familie", json={"navn": "x"}).status_code == 400
    assert aaben["nabohjaelp"].request("DELETE", "/api/familie", json={"navn": navn}).status_code == 403
    assert aaben["nabo"].request("DELETE", "/api/familie", json={"navn": navn}).status_code == 200
    with SessionLocal() as db:
        for t in (Verdict, ReviewItem, Svarlog, Person, Profile, Medlem, Invitation, User):
            assert db.scalar(select(func.count()).select_from(t).where(t.household_id == hh)) == 0, t
        assert db.get(Household, hh) is None and db.scalar(select(User.id).where(User.email == "fam-nabo@example.dk")) is None
        assert db.scalar(select(func.count()).select_from(ProfileAllergen).where(ProfileAllergen.profile_id.not_in(select(Profile.id)))) == 0
        assert db.scalar(select(func.count()).select_from(SessionToken).where(SessionToken.user_id.not_in(select(User.id)))) == 0
        f = db.scalar(select(ProductPhoto).where(ProductPhoto.fil == "fam-slet.jpg"))
        assert (f.household_id, f.taget_af, f.taget_af_user_id) == (default_household(db).id, "", None)
        assert db.scalar(select(func.count()).select_from(Allergen)) >= len(m.RULES.allergens)
    assert aaben["mor"].get(f"/api/scan/{EAN}?allergens={M}").json()["result"] == "safe", "vores svar er urørt"
    assert [(p["id"], p["valgt"]) for p in _ind(DAG, NYKODE).get("/api/personer").json()["personer"]] == [(0, True)]


def test_linket_doer_med_den_der_lavede_det(to):  # noqa: F811
    """En administrator, der er sat ned, lukket ude eller nulstillet, må ikke kunne komme ind igen ad et link fra før."""
    ret = lambda u, role: to["mor"].post(f"/api/auth/users/{u}/rettigheder", json={"role": role}).status_code  # noqa: E731
    c, r = _ny(_link(to["mor"], "admin"), "inv-admin@example.dk")
    assert r.status_code == 200
    u = _id("inv-admin@example.dk")
    for role in ("curator", "ingen"):
        assert ret(u, "admin") == 200
        c = _ind("inv-admin@example.dk", NYKODE)
        n = _link(c, "admin")
        assert to["anonym"].post("/api/invitation/se", json={"noegle": n}).status_code == 200
        assert ret(u, role) == 200
        assert _ny(n, "inv-igen@example.dk")[1].status_code == 404, role
    assert ret(u, "admin") == 200
    n = _link(_ind("inv-admin@example.dk", NYKODE), "admin")
    assert to["mor"].post(f"/api/auth/users/{u}/adgangskode", json={"password": NYKODE + "-2"}).status_code == 200
    assert ret(u, "admin") == 200 and _ny(n, "inv-igen@example.dk")[1].status_code == 404


def test_link_og_login_har_hver_sin_spaerre(to):  # noqa: F811
    ip = {"cf-connecting-ip": "203.0.113.77"}
    svar = [to["anonym"].post("/api/invitation/se", json={"noegle": "x" * 43}, headers=ip).status_code for _ in range(6)]
    assert svar == [404] * 5 + [429]
    c = TestClient(m.app)
    assert c.post("/api/auth/login", json={"email": DAG, "password": PW}, headers=ip).status_code == 200, "et gammelt link må ikke låse hjemmet ude"
    # Ét gyldigt link kan ikke bruges til at prøve mails af.
    n, ip = _link(to["mor"]), {"cf-connecting-ip": "203.0.113.78"}
    svar = [to["anonym"].post("/api/invitation/ny-konto", json={"noegle": n, "email": DAG, "name": "x", "password": NYKODE}, headers=ip).status_code for _ in range(6)]
    assert svar == [409] * 5 + [429]


def test_ja_naar_adgangskoden_nulstilles_imens(aaben, monkeypatch):
    c, n = aaben["dagplejer"], _link(aaben["nabo"])
    rigtig = m.validate_new_password

    async def imens(pw):
        import asyncio
        monkeypatch.setattr(m, "validate_new_password", rigtig)
        r = await asyncio.to_thread(lambda: aaben["mor"].post(f"/api/auth/users/{_id(DAG)}/adgangskode", json={"password": NYKODE + "-mor"}))
        assert r.status_code == 200, r.text
    monkeypatch.setattr(m, "validate_new_password", imens)
    assert c.post("/api/invitation/ja", json={"noegle": n, "password": NYKODE + "-anden", "nuvaerende": PW}).status_code == 401
    assert c.get("/api/auth/me").json().get("authenticated") is False
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Medlem)) == 0
        db.scalar(select(User).where(User.email == DAG)).midlertidig_til = None
        db.commit()


def test_varer_fra_en_slettet_familie_er_ikke_vores_arbejde(aaben):
    foer = {v["ean"] for v in aaben["mor"].get("/api/queue").json()}
    with SessionLocal() as db:
        nabo = db.scalar(select(User).where(User.email == "fam-nabo@example.dk"))
        navn, e = db.get(Household, nabo.household_id).name, "5790000077001"
        db.add(Product(ean=e, name="Naboens", ingredients_text="Mel"))
        db.flush()
        db.add(ProductPhoto(household_id=nabo.household_id, product_ean=e, slags="front", fil="arv.jpg", taget_af="nabo", taget_af_user_id=nabo.id))
        db.commit()
    assert aaben["nabo"].request("DELETE", "/api/familie", json={"navn": navn}).status_code == 200
    assert {v["ean"] for v in aaben["mor"].get("/api/queue").json()} == foer
    with SessionLocal() as db:
        db.execute(delete(ProductPhoto).where(ProductPhoto.product_ean == e))
        db.execute(delete(Product).where(Product.ean == e))
        db.commit()


def test_nyt_link_til_den_foerste_foraelder_beholder_navnet(aaben):
    d = aaben["mor"].post("/api/familier", json={"navn": "Familien Tom", "foraelder": "Bo"}).json()
    r = aaben["mor"].post(f"/api/familier/{d['id']}/invitation").json()
    assert r["navn"] == "Bo" and aaben["anonym"].post("/api/invitation/se", json={"noegle": r["noegle"]}).json()["navn"] == "Bo"
    assert aaben["mor"].delete(f"/api/familier/{d['id']}").status_code == 200
