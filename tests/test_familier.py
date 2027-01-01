"""Flere familier i den samme app (0.65.0). Varerne er fælles; intet andet må slippe over."""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

import app.main as m
from app.auth import hash_password
from app.db import SessionLocal, default_household
from app.models import (Allergen, Gentjek, Household, Person, PersonValg, Product, ProductPhoto, Profile, ProfileAllergen,
                        ReviewItem, SessionToken, Svarlog, User, Varsel, Verdict)

from test_gentjek import EAN, NY, PW, som  # noqa: F401
from test_personer import M, hus  # noqa: F401

AE = "aeg"
FREMMED = "Familien Ved Siden Af"


@pytest.fixture
def to(hus):  # noqa: F811
    """`hus` er den første familie (mælk). Her er en til: æg, med sin egen administrator og hjælper."""
    def ryd():
        with SessionLocal() as db:
            for hh in db.scalars(select(Household).where(Household.name == FREMMED)).all():
                for t in (Verdict, ReviewItem, Gentjek, Svarlog, Varsel, Person):
                    db.execute(delete(t).where(t.household_id == hh.id))
                db.execute(delete(ProductPhoto).where(ProductPhoto.household_id == hh.id))
                for u in db.scalars(select(User).where(User.household_id == hh.id)).all():
                    db.execute(delete(PersonValg).where(PersonValg.user_id == u.id))
                    db.execute(delete(SessionToken).where(SessionToken.user_id == u.id))
                    db.delete(u)
                for p in db.scalars(select(Profile).where(Profile.household_id == hh.id)).all():
                    db.delete(p)
                db.flush()
                db.delete(hh)
            db.execute(delete(ProductPhoto).where(ProductPhoto.product_ean.in_((EAN, NY))))
            db.commit()
    ryd()
    with SessionLocal() as db:
        hh = Household(name=FREMMED, token="t-" + FREMMED)
        db.add(hh)
        db.flush()
        prof = Profile(household_id=hh.id, name="")
        db.add(prof)
        db.flush()
        for a in db.scalars(select(Allergen)):
            db.add(ProfileAllergen(profile_id=prof.id, allergen_id=a.id, active=a.slug == AE, severity="strict"))
        for n, rolle in (("nabo", "admin"), ("nabohjaelp", "contributor")):
            db.add(User(household_id=hh.id, email=f"fam-{n}@example.dk", name=n, password_hash=hash_password(PW), role=rolle))
        db.commit()
    for n in ("nabo", "nabohjaelp"):
        hus[n] = TestClient(m.app)
        assert hus[n].post("/api/auth/login", json={"email": f"fam-{n}@example.dk", "password": PW}).status_code == 200
    yield hus
    ryd()


def _svar(c, ean=EAN, **v):
    r = c.post(f"/api/products/{ean}/confirm", json={"verdicts": v})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def _scan(c, slugs, ean=EAN):
    return c.get(f"/api/scan/{ean}?allergens={slugs}").json()


def test_den_ene_families_ja_goer_intet_groent_hos_den_anden(to):
    assert _svar(to["mor"], **{M: "free", AE: "free"}) == "safe"
    assert _scan(to["mor"], f"{M},{AE}")["result"] == "safe"
    d = _scan(to["nabo"], f"{M},{AE}")
    assert d["result"] != "safe" and all(a["basis"] != "manual" for a in d["allergens"])
    assert {v["ean"]: v["status"] for v in to["nabo"].get(f"/api/soeg?allergens={AE}&limit=200").json()["varer"]}[EAN] != "safe"
    assert {v["ean"]: v["status"] for v in to["nabo"].get("/api/kopi").json()["varer"]}[EAN] != "safe"
    # Uden login er det stadig den første families svar.
    assert _scan(to["anonym"], AE)["result"] == "safe"


def test_svar_i_den_ene_aendrer_ikke_den_anden(to):
    _svar(to["mor"], **{M: "free"})
    assert _svar(to["nabo"], **{AE: "free", M: "contains"}) == "safe"
    assert _scan(to["mor"], M)["result"] == "safe" and _scan(to["nabo"], M)["result"] == "unsafe"
    _svar(to["mor"], **{M: "contains"})
    assert _scan(to["nabo"], AE)["result"] == "safe"


def test_hver_sin_allergiliste_og_personer(to):
    assert to["nabo"].get("/api/personer").json()["slugs"] == [AE] and to["mor"].get("/api/personer").json()["slugs"] == [M]
    n = to["nabo"].post("/api/personer", json={"navn": "Nabobarn to", "allergener": {"soja": "strict"}, "delt": True}).json()["id"]
    assert "Nabobarn to" not in to["mor"].get("/api/personer").text + to["dagplejer"].get("/api/profiles").text
    krop = {"navn": "x", "allergener": {AE: "strict"}}
    assert to["mor"].put(f"/api/personer/{n}", json=krop).status_code == 404 and to["mor"].delete(f"/api/personer/{n}").status_code == 404
    assert to["mor"].post("/api/personer/valg", json={"valgte": [n]}).status_code == 400
    profil = to["nabo"].get("/api/profiles").json()[0]["id"]
    assert to["mor"].post(f"/api/profiles/{profil}/allergens", json={"slug": M, "active": True}).status_code == 404
    assert to["nabo"].put("/api/personer/0", json={"navn": "Nabobarn"}).status_code == 200
    assert to["mor"].get("/api/personer").json()["personer"][0]["navn"] == ""


def test_listen_historikken_og_gentjek_er_familiens(to):
    _svar(to["mor"], **{M: "free"})
    assert "mor" not in to["nabo"].get(f"/api/products/{EAN}/historik").text
    assert to["nabohjaelp"].post(f"/api/products/{EAN}/gentjek", json={"tekst": "hemmelig"}).status_code == 409, "naboen har ikke svaret"
    assert to["dagplejer"].post(f"/api/products/{EAN}/gentjek", json={"tekst": "der står mælk"}).status_code == 200
    d = _scan(to["nabo"], AE)
    assert d["gentjek"] == [] and "der står mælk" not in str(d) and d["hos_jer"]["bekraeftet"] is False and "af" not in d["hos_jer"]
    assert EAN in {v["ean"] for v in to["mor"].get("/api/queue").json()}
    assert to["nabo"].post(f"/api/queue/{EAN}/fjern").status_code == 200
    assert EAN in {v["ean"] for v in to["mor"].get("/api/queue").json()}
    with SessionLocal() as db:
        assert db.scalar(select(Gentjek).where(Gentjek.product_ean == EAN)) is not None
        assert m._venter_paa_svar(db, default_household(db).id) >= {EAN}


def test_en_ny_familie_faar_ikke_den_andens_varer_paa_listen(to):
    _svar(to["mor"], **{M: "free"})
    with SessionLocal() as db:
        db.add(ProductPhoto(household_id=default_household(db).id, product_ean=NY, slags="front", fil="fam-x.jpg", taget_af="mor"))
        db.commit()
    koe = {v["ean"] for v in to["nabo"].get("/api/queue").json() if not v["loes"]}
    assert not koe & {EAN, NY}
    _scan(to["nabo"], AE, NY)                 # nu har hun selv scannet den
    assert NY in {v["ean"] for v in to["nabo"].get("/api/queue").json()}


def test_billeder_er_faelles_men_ikke_navnet_og_ikke_retten_til_at_slette(to):
    with SessionLocal() as db:
        db.add(ProductPhoto(household_id=default_household(db).id, product_ean=EAN, slags="front", fil="fam-y.jpg", taget_af="Mor Hansen"))
        db.commit()
        nr = db.scalar(select(ProductPhoto.id).where(ProductPhoto.fil == "fam-y.jpg"))
    d = to["nabo"].get(f"/api/products/{EAN}/fotos").json()
    assert d["alle"]["front"][0]["id"] == nr and d["alle"]["front"][0]["kan_slette"] is False and "Mor Hansen" not in str(d)
    assert "Mor Hansen" in to["mor"].get(f"/api/products/{EAN}/fotos").text
    assert to["nabo"].delete(f"/api/products/{EAN}/foto/front/{nr}").status_code == 403
    assert to["mor"].delete(f"/api/products/{EAN}/foto/front/{nr}").status_code == 200


def test_en_families_groenne_holder_paa_forsiden(to, monkeypatch):
    monkeypatch.setattr(m, "KRAEV_FORSIDE", True)
    with SessionLocal() as db:
        db.add(ProductPhoto(household_id=default_household(db).id, product_ean=EAN, slags="front", fil="fam-z.jpg"))
        db.commit()
        nr = db.scalar(select(ProductPhoto.id).where(ProductPhoto.fil == "fam-z.jpg"))
    assert _svar(to["nabo"], **{AE: "free"}) == "safe", "den andens forside er god nok"
    assert to["mor"].delete(f"/api/products/{EAN}/foto/front/{nr}").status_code == 409


def test_kun_den_der_driver_appen_rammer_alle(to):
    assert to["nabo"].get("/api/auth/me").json()["ejer"] is False and to["mor"].get("/api/auth/me").json()["ejer"] is True
    assert to["nabo"].delete(f"/api/products/{EAN}").status_code == 403
    assert to["nabo"].get("/api/diagnostik").status_code == 403 and to["nabo"].get("/api/korpus").status_code == 403
    assert {u["name"] for u in to["nabo"].get("/api/auth/users").json()} == {"nabo", "nabohjaelp"}
    with SessionLocal() as db:
        mor = db.scalar(select(User.id).where(User.email == "gentjek-mor@example.dk"))
    assert to["nabo"].post(f"/api/auth/users/{mor}/adgangskode", json={"password": PW + "x"}).status_code == 404
    assert to["nabo"].post(f"/api/auth/users/{mor}/rettigheder", json={"role": "contributor"}).status_code == 404


def test_en_faelles_frugt_kan_ikke_omdoebes_under_den_anden(to):
    ean = to["nabo"].post("/api/loese", json={"name": "Prøvefrugt familie"}).json()["ean"]
    try:
        _svar_navn = {"verdicts": {AE: "free"}, "navn": "Prøvefrugt familie"}
        assert to["nabo"].post(f"/api/products/{ean}/confirm", json=_svar_navn).status_code == 200
        assert to["mor"].post(f"/api/products/{ean}/navn", json={"name": "Noget andet"}).status_code == 409
        assert _scan(to["nabo"], AE, ean)["result"] == "safe"
    finally:
        with SessionLocal() as db:
            for t in (Verdict, ReviewItem, Svarlog):
                db.execute(delete(t).where(t.product_ean == ean))
            db.execute(delete(m.ProductIngredient).where(m.ProductIngredient.product_ean == ean))
            db.execute(delete(Product).where(Product.ean == ean))
            db.commit()


def test_en_ny_oplysning_fra_off_proeves_med_hver_families_valg_om_spor(to):
    """Mor har sagt, at spor er i orden; naboen har ikke."""
    _svar(to["mor"], **{M: "free"})
    _svar(to["nabo"], **{M: "free"})
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        domme = db.execute(select(Verdict, Allergen.slug).join(Allergen, Allergen.id == Verdict.allergen_id).where(Verdict.product_ean == EAN)).all()
        for h in {v.household_id for v, _ in domme}:
            m._hold_op_mod_off([(v, s) for v, s in domme if v.household_id == h], p, "Mel. Kan indeholde spor af mælk", [], [], m._husets_spor_valg(db, h))
        ud = {v.household_id == default_household(db).id: v.modsagt for v, _ in domme}
        db.rollback()
    assert ud == {True: False, False: True}


def test_ingen_rute_slaar_op_i_den_foerste_familie_af_gammel_vane():
    kode = Path(m.__file__).read_text(encoding="utf-8")
    steder = [re.findall(r"(?m)^(?:async )?def (\w+)\(", kode[:x.start()])[-1] for x in re.finditer(r"default_household\(db\)", re.sub(r'"""[\s\S]*?"""', lambda t: " " * len(t.group()), kode))]
    assert set(steder) <= {"_hus", "_er_ejer", "_pr_familie", "_koen_nu", "korpus", "diagnostik",
                            "familier", "_tom_familie", "min_familie", "_find_invitation", "slet_familie"}, steder
