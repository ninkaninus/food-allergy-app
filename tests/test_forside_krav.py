"""
»Fri« kræver et billede af forsiden (0.36.0). Familiens beslutning: ud over
stregkoden er det det eneste, den i butikken selv kan holde varen op imod.
"""
import io
import os
import pathlib
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

import app.main as m
from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.grupper import ANDET, GRUPPER, gaet_navn, gruppe
from app.models import Allergen, Product, Profile, ProfileAllergen, User

PW, EAN, MAIL = "korrekt-hest-batteri-haefteklamme", "5700000000673", "forside@example.dk"
SAG = {"maelkeprotein": "free", "aeg": "free"}


@pytest.fixture
def c(monkeypatch):
    init_db()
    monkeypatch.setattr(m, "KRAEV_FORSIDE", True)
    with SessionLocal() as db:
        if not db.scalar(select(User).where(User.email == MAIL)):
            db.add(User(household_id=default_household(db).id, email=MAIL, name="F",
                        password_hash=hash_password(PW), role="admin"))
            db.commit()
    c = TestClient(m.app)
    assert c.post("/api/auth/login", json={"email": MAIL, "password": PW}).status_code == 200
    c.post(f"/api/products/{EAN}/navn", json={"name": "Majs"})
    yield c
    c.delete(f"/api/products/{EAN}")


def _foto(c, slags="front"):
    b = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(b, "JPEG")
    r = c.post(f"/api/products/{EAN}/foto?slags={slags}", files={"image": ("x.jpg", b.getvalue(), "image/jpeg")})
    assert r.status_code == 200
    return r.json()["foto_id"]


def _svar(c, domme, **mere):
    return c.post(f"/api/products/{EAN}/confirm", json={"verdicts": domme, **mere})


def _dom(c):
    return c.get(f"/api/scan/{EAN}?allergens=maelkeprotein,aeg").json()["result"]


def _alle(state="free"):
    with SessionLocal() as db:
        prof = db.scalar(select(Profile).where(Profile.household_id == default_household(db).id))
        return {s: state for s in db.scalars(select(Allergen.slug).join(ProfileAllergen).where(
            ProfileAllergen.profile_id == prof.id, ProfileAllergen.active.is_(True)))}


def _koe(c):
    return {v["ean"]: v for v in c.get("/api/queue").json()}.get(EAN)


def test_kravet_er_slaaet_til_naar_ingen_siger_andet():
    """Resten af suiten kører uden. Glemmes det i driften, skal det være til."""
    miljoe = {k: v for k, v in os.environ.items() if k != "KRAEV_FORSIDE"}
    r = subprocess.run([sys.executable, "-W", "ignore", "-c", "import app.main as m; print('KRAEVES', m.KRAEV_FORSIDE)"],
                       cwd=pathlib.Path(__file__).resolve().parents[1], env=miljoe, capture_output=True, text=True)
    assert "KRAEVES True" in r.stdout, r.stderr


def test_ingen_vare_bliver_groen_uden_et_billede_af_forsiden(c):
    r = _svar(c, SAG, ingredients_text="Majs, vand")
    assert r.status_code == 409 and "forsiden" in r.json()["detail"]
    assert _dom(c) != "safe"
    with SessionLocal() as db:
        assert db.get(Product, EAN).ingredients_text is None, "intet må være gemt halvt"
    _foto(c, "deklaration")
    assert _svar(c, SAG).status_code == 409, "ingredienslisten er ikke forsiden"
    _foto(c)
    assert _svar(c, SAG).status_code == 200 and _dom(c) == "safe"


def test_et_enkelt_fri_er_nok_til_at_kraeve_det(c):
    """Er mælken i dag rød og slås fra i morgen, var varen ellers sikker."""
    assert _svar(c, {"maelkeprotein": "contains", "aeg": "free"}).status_code == 409


def _groen_fra_foer(c, monkeypatch, domme=None, tekst="Majs"):
    monkeypatch.setattr(m, "KRAEV_FORSIDE", False)
    assert _svar(c, domme or SAG, ingredients_text=tekst).status_code == 200
    monkeypatch.setattr(m, "KRAEV_FORSIDE", True)
    assert _dom(c) == "safe"


def test_en_groen_vare_fra_foer_kan_altid_rettes_til_roed(c, monkeypatch):
    """Panelet sender ALLE svar tilbage, også dem, der står. Før blev det afvist, og
    varen blev stående som grøn, efter en forælder havde sagt, at der er mælk i."""
    _groen_fra_foer(c, monkeypatch)
    assert _svar(c, {"maelkeprotein": "contains", "aeg": "free"}, ingredients_text="Majs, mælk").status_code == 200
    assert _dom(c) == "unsafe"
    # Tilbage til fri er et nyt »fri«.
    assert _svar(c, SAG).status_code == 409 and _dom(c) == "unsafe"


def test_teksten_kan_rettes_men_et_nyt_fri_kraever_billedet(c, monkeypatch):
    _groen_fra_foer(c, monkeypatch)
    assert _svar(c, SAG, ingredients_text="Majs og salt").status_code == 200
    assert _svar(c, {**SAG, "jordbaer": "free"}).status_code == 409


def test_et_fri_der_er_modsagt_staar_ikke_mere(c, monkeypatch):
    _groen_fra_foer(c, monkeypatch)
    with SessionLocal() as db:
        db.get(Product, EAN).ingredients_text = "Majs, skummetmælk"
        db.get(Product, EAN).ingredients_hash = "andet"
        db.commit()
    assert _dom(c) == "unsafe"
    assert _svar(c, SAG).status_code == 409


def test_en_roed_vare_mangler_ikke_en_forside(c, monkeypatch):
    monkeypatch.setattr(m, "KRAEV_FORSIDE", False)
    _svar(c, {**_alle(), "maelkeprotein": "contains"}, ingredients_text="Mælk")
    monkeypatch.setattr(m, "KRAEV_FORSIDE", True)
    assert _koe(c) is None


def test_en_modsagt_vare_mangler_ikke_kun_en_forside(c, monkeypatch):
    _groen_fra_foer(c, monkeypatch, _alle())
    assert _koe(c)["mangler"] == "forside"
    with SessionLocal() as db:
        db.get(Product, EAN).ingredients_text = "Majs, skummetmælk"
        db.get(Product, EAN).ingredients_hash = "andet"
        db.commit()
    assert (_koe(c) or {}).get("mangler") != "forside"


def test_siden_faar_at_vide_om_kravet_er_slaaet_fra(c, monkeypatch):
    assert c.get("/api/auth/me").json()["kraev_forside"] is True
    monkeypatch.setattr(m, "KRAEV_FORSIDE", False)
    assert c.get("/api/auth/me").json()["kraev_forside"] is False
    yml = (pathlib.Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text(encoding="utf-8")
    assert "KRAEV_FORSIDE" in yml, "sat i .env har det ellers ingen virkning"


def test_en_roed_vare_kan_svares_uden(c):
    assert _svar(c, {"maelkeprotein": "contains"}).status_code == 200 and _dom(c) == "unsafe"
    assert _svar(c, {}, ingredients_text="Majs").status_code == 200, "en tekst alene er ikke et svar"


def test_det_sidste_forsidebillede_af_en_groen_vare_kan_ikke_slettes(c):
    foerste = _foto(c)
    _svar(c, SAG)
    def kan(i):
        front = c.get(f"/api/products/{EAN}/fotos").json()["alle"]["front"]
        return {f["id"]: f["kan_slette"] for f in front}[i]
    assert kan(foerste) is False
    assert c.delete(f"/api/products/{EAN}/foto/front/{foerste}").status_code == 409
    andet = _foto(c)
    assert kan(foerste) and kan(andet)
    assert c.delete(f"/api/products/{EAN}/foto/front/{foerste}").status_code == 200
    assert kan(andet) is False
    _svar(c, {"maelkeprotein": "contains", "aeg": "contains"})
    assert c.delete(f"/api/products/{EAN}/foto/front/{andet}").status_code == 200


def test_en_groen_vare_fra_foer_bliver_groen_men_staar_paa_listen(c, monkeypatch):
    monkeypatch.setattr(m, "KRAEV_FORSIDE", False)
    _svar(c, _alle(), ingredients_text="Majs")
    monkeypatch.setattr(m, "KRAEV_FORSIDE", True)
    assert _dom(c) == "safe"
    v = _koe(c)
    assert (v["mangler"], v["kan_goeres_nu"], v["tilfoejet"]) == ("forside", False, True)
    c.post(f"/api/queue/{EAN}/fjern")
    assert _koe(c) is None
    c.get(f"/api/scan/{EAN}")
    _svar(c, {"maelkeprotein": "contains"})
    _foto(c)
    assert _koe(c) is None or _koe(c)["mangler"] != "forside"


# --- hylder og navne ---------------------------------------------------------

@pytest.mark.parametrize("navn,hylde", [
    ("Blandet Saft C", "Drikkevarer"), ("Coconut milk", "Mælk, smør og ost"), ("Digestive classic", "Kiks og kager"),
    ("Estragon Mayo", "Sauce og krydderier"), ("Langkornede Jasminris", "Pasta og ris"), ("Penne", "Pasta og ris"),
    ("Stege- Og Bagemargarine", "Mælk, smør og ost"), ("Surdejs baguettes med rug", "Brød"),
    ("granola m kokos og banan", "Morgenmad"), ("Økologisk Havre Drik", "Mælk, smør og ost"),
    ("Kokosmælk", "Mælk, smør og ost"), ("Riskiks", "Kiks og kager"), ("Jordbær is", "Snacks og slik"),
    ("Yoghurt jordbær", "Mælk, smør og ost"), ("Skyr med jordbær", "Mælk, smør og ost"), ("Chips løg", "Snacks og slik"),
    ("Flødeboller", "Snacks og slik"), ("Kartoffelmel", "Bagning"), ("Rugbroed", "Brød"), ("Digestive", "Kiks og kager"),
    ("Anis", ANDET), ("Uden navn", ANDET), ("", ANDET), (None, ANDET), ("(((*", ANDET),
])
def test_hylden_kommer_af_navnet(navn, hylde):
    assert gruppe(navn, m._soegenoegle) == hylde


def test_et_ord_staar_kun_paa_en_hylde():
    ordene = [o for v in GRUPPER.values() for o in v]
    assert len(ordene) == len(set(ordene))


@pytest.mark.parametrize("liste,navn", [
    ("42 % rugmel, surdej (vand, rugmel), vand, hvedemel, gær, salt.", "Rugbrød"),
    ("Hvedemel, 39% surdej (rugkerner), vand, gær", None),
    ("41,5% rapsolie, 39% vand, 13,5% kokosolie, salt, emulgatorer (E 322)", "Margarine"),
    ("45% rapsolie, vand, æggeblomme, emulgator", None),
    ("55% økologisk majsmel, 45% økologisk rismel.", "Majsmel og rismel"),
    ("60 % kikærter, 39,99 % vand, antioxidant (E300).", "Kikærter"),
    ("Finvalsede havregryn. Kan indeholde spor af hvede.", "Finvalsede havregryn"),
    ("sugar, palm oil, HAZELNUTS (13%), skimmed MILK powder", None),
    ("Se bagsiden", None), ("Ingen", None), ("_ EH l ra i. SA hø dl sd vs", None), ("", None), (None, None),
])
def test_navn_gaettet_af_ingredienserne(liste, navn):
    assert gaet_navn(liste) == navn


def test_forslag_af_ingredienserne_naar_der_ingen_forside_er(c):
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        p.navn_manuelt, p.ingredients_text = None, "42 % rugmel, surdej, vand, gær"
        db.commit()
    d = c.get(f"/api/products/{EAN}/navneforslag").json()
    assert (d["navn"], d["kilde"], d["venter"]) == ("Rugbrød", "ingredienserne", False)
    with SessionLocal() as db:
        assert db.get(Product, EAN).visningsnavn is None, "et bud er ikke et navn"


def test_gruppen_roerer_ikke_dommen(c):
    """Hylden er filterlaget. En vare med mælk er rød på enhver hylde, og
    summen af hylderne er hele listen."""
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        p.navn_manuelt, p.ingredients_text = "Xylofon rugbrød", "Rugmel, skummetmælk"
        db.commit()
    def soeg(**p):
        return c.get("/api/soeg", params={"allergens": "maelkeprotein", "limit": 200, **p}).json()
    d = soeg(q="xylofon")
    assert [(v["gruppe"], v["status"]) for v in d["varer"]] == [("Brød", "unsafe")]
    assert d["facetter"]["gruppe"] == [{"navn": "Brød", "antal": 1}]
    assert EAN in {v["ean"] for v in soeg(gruppe="Brød")["varer"]}
    assert EAN not in {v["ean"] for v in soeg(gruppe="Brød", status="safe")["varer"]}
    tom = soeg(gruppe="Drikkevarer", q="xylofon")
    assert tom["varer"] == [] and {"navn": "Drikkevarer", "antal": 0} in tom["facetter"]["gruppe"]
    alt = soeg()
    assert sum(g["antal"] for g in alt["facetter"]["gruppe"]) == alt["antal"] == len(alt["varer"])
    orden = [*GRUPPER, ANDET]
    set_ = [orden.index(v["gruppe"]) for v in alt["varer"]]
    assert set_ == sorted(set_), "hylde for hylde"
    with SessionLocal() as db:
        db.get(Product, EAN).navn_manuelt = "Xylofon saft"
        db.commit()
    assert EAN in {v["ean"] for v in soeg(q="drikkevarer")["varer"]}, "man kan søge på hylden"
    with SessionLocal() as db:
        db.get(Product, EAN).navn_manuelt = "Xylofon tofu"
        db.commit()
    assert EAN not in {v["ean"] for v in soeg(q="mælk")["varer"]}, "»mælk« er en vare, ikke en hylde"
    assert EAN in {v["ean"] for v in soeg(q="mælk, smør og ost")["varer"]}
