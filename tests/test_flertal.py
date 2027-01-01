"""Uden login giver flertallet af familier farven (0.69.0). Med login: kun ens egen familie."""
import pytest
from sqlalchemy import delete, select

import app.main as m
from app.db import SessionLocal
from app.models import Allergen, Household, Product, Verdict

from test_gentjek import EAN, som  # noqa: F401
from test_personer import M, hus  # noqa: F401

AE = "aeg"
FREMMEDE = [f"flertal-{i}" for i in range(5)]


@pytest.fixture
def mange(hus):  # noqa: F811
    def ryd(db):
        hh = db.scalars(select(Household.id).where(Household.name.in_(FREMMEDE))).all()
        db.execute(delete(Verdict).where(Verdict.household_id.in_(hh)))
        db.execute(delete(Household).where(Household.id.in_(hh)))
        db.commit()
    with SessionLocal() as db:
        ryd(db)
        for n in FREMMEDE:
            db.add(Household(name=n, token="t-" + n))
        p = db.get(Product, EAN)
        p.ingredients_text, p.navn_manuelt = "Hvedemel, vand, salt", "Kiks"
        p.ingredients_hash = m.ingredients_hash(p.ingredients_text)
        db.commit()

    def stem(*svar, slug=AE, spor="strict", haesh=None):
        """Én familie pr. svar: "f"ri, "i"ndeholder eller "-" ubesvaret."""
        with SessionLocal() as db:
            hh = db.scalars(select(Household.id).where(Household.name.in_(FREMMEDE)).order_by(Household.id)).all()
            db.execute(delete(Verdict).where(Verdict.household_id.in_(hh), Verdict.product_ean == EAN))
            a = db.scalar(select(Allergen.id).where(Allergen.slug == slug))
            for h, s in zip(hh, svar):
                if s != "-":
                    db.add(Verdict(household_id=h, product_ean=EAN, allergen_id=a, state="free" if s == "f" else "contains", basis="manual", evidence=[],
                                   spor_valg=spor, ingredients_hash=haesh or db.get(Product, EAN).ingredients_hash, modsagt=False, decided_by="x"))
            db.commit()
    yield hus, stem
    with SessionLocal() as db:
        ryd(db)


def _set(c, slug=AE):
    d = c.get(f"/api/scan/{EAN}?allergens={slug}").json()
    s = next(v["status"] for v in c.get(f"/api/soeg?allergens={slug}&q=kiks").json()["varer"] if v["ean"] == EAN)
    assert s == d["result"], "listen og varen skal sige det samme"
    return d["result"], d["allergens"][0].get("stemmer")


@pytest.mark.parametrize("svar, farve, tal", [
    ("fff", "safe", (3, 0)), ("ffffi", "safe", (4, 1)), ("iif", "unsafe", (1, 2)), ("ffii", "caution", (2, 2)), ("f--ii", "unsafe", (1, 2)), ("iii", "unsafe", (0, 3)),
])
def test_flertallet_og_ubesvaret_taeller_ikke(mange, svar, farve, tal):
    hus, stem = mange  # noqa: F811
    stem(*svar)
    f, s = _set(hus["anonym"])
    assert (f, (s["fri"], s["indeholder"])) == (farve, tal)
    # Med login er de andres stemmer aldrig et svar.
    f, s = _set(hus["mor"])
    assert s is None and f in ("unverified", "caution")


def test_foerst_naar_familier_nok_har_svaret(mange, monkeypatch):
    hus, stem = mange  # noqa: F811
    assert m.FLERTAL_FRA == 3
    stem("f", "f")
    with SessionLocal() as db:      # andre testfiler deler databasen og kan have svar fra flere familier
        nu = len(set(db.scalars(select(Verdict.household_id).where(Verdict.basis == "manual"))))
    monkeypatch.setattr(m, "FLERTAL_FRA", nu + 1)
    assert _set(hus["anonym"]) == ("unverified", None)
    stem("f", "f", "i")
    f, s = _set(hus["anonym"])
    assert (f, s["fri"], s["indeholder"]) == ("safe", 2, 1), "den tredje er med nu, i mindretal"


def test_vores_eget_svar_er_en_stemme_som_de_andres(mange):
    hus, stem = mange  # noqa: F811
    stem("f", "f")
    hus["mor"].post(f"/api/products/{EAN}/confirm", json={"verdicts": {AE: "contains"}})
    f, s = _set(hus["anonym"])
    assert (f, s["fri"], s["indeholder"]) == ("safe", 2, 1)
    assert _set(hus["mor"])[0] == "unsafe", "men med login gælder vores eget"


def test_en_gammel_opskrift_og_spor_taeller_ikke_som_fri(mange):
    hus, stem = mange  # noqa: F811
    stem("f", "f", "f", haesh="gammel")
    assert _set(hus["anonym"]) == ("unverified", None)
    stem("f", "f", "f", spor="spor_ok")
    assert _set(hus["anonym"]) == ("unverified", None)
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        p.ingredients_text = "Hvedemel, vand. Kan indeholde spor af æg"
        p.ingredients_hash = m.ingredients_hash(p.ingredients_text)
        db.commit()
    stem("i", "i", "i", spor="spor_nej")
    f, s = _set(hus["anonym"])
    assert (f, s) == ("caution", {"fri": 0, "indeholder": 0, "spor": 3})


def test_ingen_har_svaret_saa_laeser_appen_selv(mange):
    hus, stem = mange  # noqa: F811
    stem("f", "f", "f", slug=M)
    assert _set(hus["anonym"], AE) == ("unverified", None)
    with SessionLocal() as db:
        db.get(Product, EAN).ingredients_text = "Hvedemel, æg"
        db.commit()
    assert _set(hus["anonym"], AE)[0] == "unsafe"


def test_hvem_der_har_svaret_siges_ikke(mange):
    hus, stem = mange  # noqa: F811
    stem("f", "f", "i")
    d = hus["anonym"].get(f"/api/scan/{EAN}?allergens={AE}")
    assert "flertal-" not in d.text and "decided_by" not in d.text


def _stem(db, svar):
    """svar: [(tilstand, spor_valg)], én pr. familie."""
    hh = db.scalars(select(Household.id).where(Household.name.in_(FREMMEDE)).order_by(Household.id)).all()
    db.execute(delete(Verdict).where(Verdict.household_id.in_(hh), Verdict.product_ean == EAN))
    a, h_ = db.scalar(select(Allergen.id).where(Allergen.slug == AE)), db.get(Product, EAN).ingredients_hash
    for h, (tilstand, spor) in zip(hh, svar):
        db.add(Verdict(household_id=h, product_ean=EAN, allergen_id=a, state=tilstand, basis="manual", evidence=[], spor_valg=spor, ingredients_hash=h_, modsagt=False, decided_by="x"))
    db.commit()


def test_fri_skal_vaere_flere_end_alle_de_andre_tilsammen(mange):
    hus, _ = mange  # noqa: F811
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        p.ingredients_text = "Hvedemel, vand. Kan indeholde spor af æg"
        p.ingredients_hash = m.ingredients_hash(p.ingredients_text)
        db.commit()
        _stem(db, [("free", "strict"), ("free", "strict"), ("contains", "strict"), ("contains", "spor_nej")])
    assert _set(hus["anonym"]) == ("caution", {"fri": 2, "indeholder": 1, "spor": 1}), "to mod to er ikke et flertal"
    with SessionLocal() as db:
        _stem(db, [("free", "strict"), ("trace_risk", "strict"), ("trace_risk", "strict")])
    assert _set(hus["anonym"])[0] == "caution", "et svar om spor er også et svar"


def test_uenighed_ses_i_listen_og_foreslaas_ikke_i_stedet(mange):
    hus, stem = mange  # noqa: F811
    vare = lambda: next(v for v in hus["anonym"].get(f"/api/soeg?allergens={AE}&q=kiks").json()["varer"] if v["ean"] == EAN)  # noqa: E731
    stem("f", "f", "f")
    assert vare()["status"] == "safe" and vare()["uenig"] is False
    stem("f", "f", "f", "i")
    assert vare()["status"] == "safe" and vare()["uenig"] is True
    with SessionLocal() as db:
        db.get(Product, EAN).ingredients_text = "Hvedemel, æg"
        db.commit()
    stem("f", "f", "f")
    a = hus["anonym"].get(f"/api/scan/{EAN}?allergens={AE}").json()["allergens"][0]
    assert (a["state"], a["laest"]) == ("free", "contains") and vare()["uenig"] is True, "appen læser det i listen"
