"""
Besked på telefonen, når noget venter på svar (0.40.0).
"""
import datetime as dt
import io
import json
import pathlib
import stat

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete, select

import app.besked as b
import app.main as m
from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.models import BeskedModtager, User, Varsel, now

PW = "korrekt-hest-batteri-haefteklamme"
EAN, EAN2 = "5700000000741", "5700000000758"
FCM = "https://fcm.googleapis.com/fcm/send/"
ROLLER = {"mor": "admin", "far": "curator", "dagplejer": "contributor"}


def _telefon():
    privat = ec.generate_private_key(ec.SECP256R1())
    return privat, {"p256dh": b.b64(b._punkt(privat.public_key())), "auth": b.b64(b"0123456789abcdef")}


@pytest.fixture
def som(monkeypatch):
    init_db()
    ud = {"anonym": TestClient(m.app)}
    with SessionLocal() as db:
        db.execute(delete(Varsel))
        db.execute(delete(BeskedModtager))
        for navn, rolle in ROLLER.items():
            u = db.scalar(select(User).where(User.email == f"besked-{navn}@example.dk"))
            if u is None:
                u = User(household_id=default_household(db).id, email=f"besked-{navn}@example.dk", name=navn,
                         password_hash=hash_password(PW), role=rolle)
                db.add(u)
            u.active, u.role = True, rolle
        db.commit()
    for navn in ROLLER:
        ud[navn] = TestClient(m.app)
        assert ud[navn].post("/api/auth/login", json={
            "email": f"besked-{navn}@example.dk", "password": PW}).status_code == 200
    ud["sendt"] = []
    ud["svar"] = {}
    monkeypatch.setattr(b, "send", lambda modt, indhold: ud["sendt"].append((modt.adresse[len(FCM):], indhold))
                        or ud["svar"].get(modt.adresse[len(FCM):], "sendt"))
    yield ud
    for e in (EAN, EAN2):
        ud["mor"].delete(f"/api/products/{e}")
    with SessionLocal() as db:
        db.execute(delete(Varsel))
        db.execute(delete(BeskedModtager))
        db.commit()


def _til(c, navn, adresse=None):
    return c.post("/api/besked", json={"adresse": adresse or FCM + navn, **_telefon()[1]})


def _foto(c, ean=EAN, slags="deklaration"):
    f = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(f, "JPEG")
    assert c.post(f"/api/products/{ean}/foto?slags={slags}",
                  files={"image": ("x.jpg", f.getvalue(), "image/jpeg")}).status_code == 200


def _senere(minutter=5):
    return b.ryd_op_og_send(m._venter_paa_svar, now().replace(tzinfo=None) + dt.timedelta(minutes=minutter))


# --- krypteringen -------------------------------------------------------------

def test_krypteringen_er_rfc_8291s_eget_eksempel():
    """Appendix A. Passer det, kan enhver browser læse den."""
    privat = ec.derive_private_key(int.from_bytes(b.ub64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1())
    ud = b.krypter(
        b"When I grow up, I want to be a watermelon",
        "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
        "BTBZMqHH6r4Tts7J_aSIgg", _privat=privat, _salt=b.ub64("DGv6ra1nlYgDCS1FRnbzlw"))
    assert b.b64(ud) == (
        "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6Tlz"
        "AC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


def test_beviset_er_til_den_rigtige_tjeneste_og_uden_persondata(monkeypatch):
    kald = {}

    def post(url, **kw):
        kald.update(url=url, **kw)
        return type("R", (), {"status_code": kald.get("kode", 201)})()

    monkeypatch.setattr(b.httpx, "post", post)
    modt = BeskedModtager(adresse=FCM + "abc", **_telefon()[1])
    assert b.send(modt, {"antal": 2}) == "sendt"
    t = dict(x.strip().split("=", 1) for x in kald["headers"]["Authorization"][6:].split(","))
    offentlig = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b.ub64(t["k"]))
    d = jwt.decode(t["t"], offentlig, algorithms=["ES256"], audience="https://fcm.googleapis.com")
    assert set(d) == {"aud", "exp", "sub"} and "@" not in d["sub"]
    assert kald["follow_redirects"] is False and b"antal" not in kald["content"]
    for kode, ud in ((404, "væk"), (410, "væk"), (429, "fejl"), (500, "fejl"), (302, "fejl")):
        kald["kode"] = kode
        assert b.send(modt, {"antal": 2}) == ud


def test_noeglen_er_kun_til_ejeren_og_bliver_den_samme():
    assert b.offentlig_noegle() == b.offentlig_noegle() and len(b.ub64(b.offentlig_noegle())) == 65
    assert stat.S_IMODE((b.DATA_DIR / "besked-noegle.pem").stat().st_mode) == 0o600
    assert not (b.DATA_DIR / "besked-noegle.ny").exists()


@pytest.mark.parametrize("adresse,ok", [
    (FCM + "x", True), ("https://web.push.apple.com/x", True), ("https://updates.push.services.mozilla.com/wpush/x", True),
    ("https://db5p.notify.windows.com/w/?token=x", True),
    ("http://fcm.googleapis.com/x", False), ("https://10.0.0.1/x", False), ("https://localhost/x", False),
    ("https://fcm.googleapis.com.ond.dk/x", False), ("https://ond.dk/fcm.googleapis.com", False),
    ("https://fcm.googleapis.com@ond.dk/x", False), ("https://fcm.googleapis.com:8443/x", False),
    (FCM + "\x00", False), (FCM + "æ", False), (FCM + "a b", False), ("https://10.0.0.1\\.push.apple.com/x", False),
    ("https://ondpush.apple.com/x", False), ("https://fcm.googleapis.com:x/", False), ("", False),
])
def test_serveren_kan_kun_sendes_til_de_kendte_tjenester(adresse, ok):
    assert b.tilladt(adresse) is ok


# --- hvem og hvornår -----------------------------------------------------------

def test_kun_familien_kan_slaa_det_til(som):
    for hvem, kode in (("anonym", 401), ("dagplejer", 403)):
        assert som[hvem].get("/api/besked").status_code == kode
        assert _til(som[hvem], "x").status_code == kode
        assert som[hvem].post("/api/besked/proev", json={"adresse": FCM + "x"}).status_code == kode
    assert _til(som["mor"], "mor").status_code == 200
    assert _til(som["mor"], "x", "https://10.0.0.1/x").status_code == 400
    assert som["mor"].post("/api/besked", json={"adresse": FCM + "y", "p256dh": "AAAA", "auth": "AAAA"}).status_code == 400
    # Den andens telefon kan jeg hverken prøve eller slå fra.
    assert som["far"].post("/api/besked/proev", json={"adresse": FCM + "mor"}).status_code == 404
    som["far"].post("/api/besked/fra", json={"adresse": FCM + "mor"})
    assert som["mor"].post("/api/besked/proev", json={"adresse": FCM + "mor"}).json() == {"sendt": True}
    assert som["sendt"] == [("mor", {"proev": True})]


def test_dagplejeren_sender_og_begge_foraeldre_faar_een_besked(som):
    _til(som["mor"], "mor")
    _til(som["far"], "far")
    for slags in ("front", "deklaration"):
        _foto(som["dagplejer"], EAN, slags)
        _foto(som["dagplejer"], EAN2, slags)
    assert _senere(1) == 0 and som["sendt"] == [], "hun er måske ikke færdig"
    assert _senere(5) == 2
    assert sorted(som["sendt"]) == [("far", {"antal": 2}), ("mor", {"antal": 2})], "to varer, én besked, kun et antal"
    assert _senere(10) == 0, "ikke igen om det samme"


def test_man_faar_ikke_besked_om_sit_eget(som):
    _til(som["mor"], "mor")
    _til(som["far"], "far")
    _foto(som["mor"])
    _senere()
    assert som["sendt"] == [("far", {"antal": 1})]


def test_er_den_besvaret_imens_kommer_der_ingen(som):
    _til(som["far"], "far")
    _foto(som["mor"])
    sag = {a["slug"]: "contains" for a in som["mor"].get("/api/profiles").json()[0]["allergens"] if a["active"]}
    som["mor"].post(f"/api/products/{EAN}/navn", json={"name": "Majs"})
    som["mor"].post(f"/api/products/{EAN}/confirm", json={"verdicts": sag})
    assert _senere() == 0 and som["sendt"] == []
    with SessionLocal() as db:
        assert not db.scalars(select(Varsel)).all(), "og det er glemt"


def test_bliver_hun_ved_ventes_der_ikke_for_evigt(som):
    _til(som["mor"], "mor")
    _foto(som["dagplejer"])
    with SessionLocal() as db:
        db.scalar(select(Varsel)).created_at -= dt.timedelta(minutes=16)
        db.commit()
    _foto(som["dagplejer"], EAN2)
    assert _senere(0) == 1 and som["sendt"] == [("mor", {"antal": 2})]


def test_en_modsagt_vare_siges_een_gang(som):
    from app.models import Product
    _til(som["far"], "far")
    sag = {a["slug"]: "free" for a in som["mor"].get("/api/profiles").json()[0]["allergens"] if a["active"]}
    som["mor"].post(f"/api/products/{EAN}/navn", json={"name": "Majs"})
    som["mor"].post(f"/api/products/{EAN}/confirm", json={"verdicts": sag, "ingredients_text": "Majs"})
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        p.ingredients_text, p.ingredients_hash = "Majs, skummetmælk", "andet"
        p.fetched_at = now().replace(tzinfo=None)
        db.commit()
    for _ in range(3):
        som["mor"].get(f"/api/scan/{EAN}")
    with SessionLocal() as db:
        assert len(db.scalars(select(Varsel)).all()) == 1
    assert _senere() == 1 and som["sendt"] == [("far", {"antal": 1})]


def test_den_der_ikke_er_familie_mere_faar_intet(som):
    _til(som["mor"], "mor")
    _til(som["far"], "far")
    with SessionLocal() as db:
        db.scalar(select(User).where(User.email == "besked-far@example.dk")).role = "contributor"
        db.scalar(select(User).where(User.email == "besked-mor@example.dk")).active = False
        db.commit()
    _foto(som["dagplejer"])
    assert _senere() == 0 and som["sendt"] == []


def test_vaek_telefon_og_log_ud_alle_steder(som):
    _til(som["mor"], "mor")
    _til(som["far"], "far")
    som["svar"]["mor"] = "væk"
    _foto(som["dagplejer"])
    assert _senere() == 1
    som["far"].post("/api/auth/logout-alle")
    with SessionLocal() as db:
        assert [(m_.adresse, m_.doed_at is not None) for m_ in db.scalars(select(BeskedModtager))] == [(FCM + "mor", True)]


def test_en_doed_adresse_kan_ikke_meldes_til_igen_men_en_ny_kan(som):
    """Telefonen viste »Slået til« og fik intet: adressen var død, serveren slettede den, og
    telefonen meldte den samme til igen, hver gang appen blev åbnet (0.57.0)."""
    assert "doed" not in _til(som["mor"], "gammel").json()
    som["svar"]["gammel"] = "væk"
    _foto(som["dagplejer"])
    _senere()
    assert _til(som["mor"], "gammel").json()["doed"] is True
    assert som["mor"].post("/api/besked/proev", json={"adresse": FCM + "gammel"}).status_code == 404
    assert "doed" not in _til(som["mor"], "ny").json()
    som["sendt"].clear()
    _foto(som["dagplejer"], EAN2)
    _senere()
    assert som["sendt"] == [("ny", {"antal": 1})], "den døde bliver ikke spurgt igen"


def test_ogsaa_en_proeve_opdager_at_den_er_doed(som):
    _til(som["mor"], "x")
    som["svar"]["x"] = "væk"
    assert som["mor"].post("/api/besked/proev", json={"adresse": FCM + "x"}).json() == {"sendt": False}
    assert _til(som["mor"], "x").json()["doed"] is True


def test_en_afvisning_staar_i_loggen_uden_adressen(monkeypatch, capsys):
    monkeypatch.setattr(b.httpx, "post", lambda url, **kw: type("R", (), {"status_code": 403})())
    assert b.send(BeskedModtager(adresse=FCM + "hemmelig", **_telefon()[1]), {"antal": 1}) == "fejl"
    ud = capsys.readouterr().out
    assert "403" in ud and "fcm.googleapis.com" in ud and "hemmelig" not in ud


def test_den_samme_telefon_skifter_ejer_og_der_er_et_loft(som):
    _til(som["mor"], "faelles")
    _til(som["far"], "faelles")
    with SessionLocal() as db:
        (r,) = db.scalars(select(BeskedModtager)).all()
        assert db.get(User, r.user_id).name == "far"
    for n in range(8):
        _til(som["far"], f"t{n}")
    with SessionLocal() as db:
        assert {r.adresse[len(FCM):] for r in db.scalars(select(BeskedModtager))} == {"t3", "t4", "t5", "t6", "t7"}


def test_en_tjeneste_der_fejler_stopper_ikke_de_andre(som, monkeypatch):
    _til(som["mor"], "mor")
    _til(som["far"], "far")
    som["svar"]["mor"] = "fejl"
    _foto(som["dagplejer"])
    assert _senere() == 1 and len(som["sendt"]) == 2


def test_en_uventet_fejl_paa_een_telefon_koster_ikke_de_andre(som, monkeypatch):
    _til(som["mor"], "mor")
    _til(som["far"], "far")

    def send(modt, indhold):
        if modt.adresse.endswith("mor"):
            raise RuntimeError("noget helt andet")
        som["sendt"].append(modt.adresse[len(FCM):])
        return "sendt"

    monkeypatch.setattr(b, "send", send)
    _foto(som["dagplejer"])
    assert _senere() == 1 and som["sendt"] == ["far"]


@pytest.mark.parametrize("grund", ["maybe_hit", "no_ingredients", "nyt_foto"])
def test_en_modsagt_vare_der_venter_i_forvejen_siges_ikke_ved_hver_scanning(som, grund):
    from app.models import Product, ReviewItem
    sag = {a["slug"]: "free" for a in som["mor"].get("/api/profiles").json()[0]["allergens"] if a["active"]}
    som["mor"].post(f"/api/products/{EAN}/confirm", json={"verdicts": sag, "ingredients_text": "Majs"})
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        p.ingredients_text, p.ingredients_hash = "Majs, skummetmælk", "andet"
        p.fetched_at = now().replace(tzinfo=None)
        db.execute(delete(ReviewItem).where(ReviewItem.product_ean == EAN))
        db.add(ReviewItem(household_id=default_household(db).id, product_ean=EAN, reason=grund,
                          created_at=now().replace(tzinfo=None)))
        db.commit()
    for _ in range(3):
        som["mor"].get(f"/api/scan/{EAN}")
    with SessionLocal() as db:
        assert not db.scalars(select(Varsel)).all()


def test_tallet_i_bunden_er_alle_varer(som):
    foer = som["anonym"].get("/api/attribution").json()["varer"]
    som["mor"].post(f"/api/products/{EAN}/navn", json={"name": "Majs"})
    assert som["anonym"].get("/api/attribution").json()["varer"] == foer + 1


def test_service_workeren_gemmer_kun_skallen():
    """Appen skal kunne åbnes uden signal (0.48.0). Men et svar fra serveren må aldrig gemmes
    her: det ville ligne et nyt. Og siden hentes frisk, når der er net."""
    r = TestClient(m.app).get("/besked-sw.js")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache" and "javascript" in r.headers["content-type"]
    kode = r.text.split("*/", 1)[1]
    for forbudt in ("/api", "importScripts", "indexedDB"):
        assert forbudt not in kode, forbudt
    assert kode.count("respondWith") == 3 and "e.request.method !== 'GET'" in kode
    assert "navn" not in r.text.split("*/")[1], "intet varenavn i beskeden"


def test_doede_fortraenger_ikke_en_levende(som):
    _til(som["mor"], "tablet")
    for i in range(6):
        _til(som["mor"], f"t{i}")
        som["svar"][f"t{i}"] = "væk"
        som["mor"].post("/api/besked/proev", json={"adresse": FCM + f"t{i}"})
    with SessionLocal() as db:
        r = [(x.adresse[-6:], x.doed_at is None) for x in db.scalars(select(BeskedModtager))]
    assert len(r) <= 5 and ("tablet", True) in r, r
