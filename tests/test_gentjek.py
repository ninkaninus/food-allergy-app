"""Uenig i et svar: alle med login kan bede om et gentjek (0.58.0)."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

import app.besked as b
import app.main as m
from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.models import Gentjek, Product, ProductIngredient, ReviewItem, User, Varsel, Verdict

PW = "korrekt-hest-batteri-haefteklamme"
EAN, NY = "5700000009016", "5700000009023"
ROLLER = {"mor": "admin", "far": "curator", "dagplejer": "contributor"}


@pytest.fixture
def som(monkeypatch):
    monkeypatch.setattr(m, "KRAEV_FORSIDE", False)
    init_db()

    def ryd(db):
        for model in (Gentjek, Verdict, ReviewItem, ProductIngredient):
            db.execute(delete(model).where(model.product_ean.in_((EAN, NY))))
        db.execute(delete(Product).where(Product.ean.in_((EAN, NY))))
        db.execute(delete(Varsel))
        db.commit()
    with SessionLocal() as db:
        ryd(db)
        for n, rolle in ROLLER.items():
            if db.scalar(select(User).where(User.email == f"gentjek-{n}@example.dk")) is None:
                db.add(User(household_id=default_household(db).id, email=f"gentjek-{n}@example.dk", name=n,
                            password_hash=hash_password(PW), role=rolle))
        for e in (EAN, NY):
            db.add(Product(ean=e, navn_manuelt="Kiks", ingredients_text="Mel, vand", source="off",
                           fetched_at=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)))
        db.commit()
    ud = {"anonym": TestClient(m.app)}
    for n in ROLLER:
        ud[n] = TestClient(m.app)
        assert ud[n].post("/api/auth/login", json={"email": f"gentjek-{n}@example.dk", "password": PW}).status_code == 200
    ud["alt"] = {a["slug"]: "free" for a in ud["mor"].get("/api/profiles").json()[0]["allergens"] if a["active"]}
    assert ud["mor"].post(f"/api/products/{EAN}/confirm", json={"verdicts": ud["alt"]}).status_code == 200
    yield ud
    with SessionLocal() as db:
        ryd(db)


def _bed(c, tekst="", ean=EAN):
    return c.post(f"/api/products/{ean}/gentjek", json={"tekst": tekst})


def _scan(c):
    return c.get(f"/api/scan/{EAN}?allergens=maelkeprotein").json()


def _koe(c):
    return {v["ean"]: v for v in c.get("/api/queue").json()}.get(EAN)


def test_dagplejeren_beder_og_svaret_staar(som):
    assert _koe(som["mor"]) is None and _scan(som["mor"])["result"] == "safe"
    assert _bed(som["anonym"]).status_code == 401
    r = _bed(som["dagplejer"], "  der står\nmælk\x00 på bagsiden ")
    assert r.status_code == 200 and r.json()["gentjek"][0]["tekst"] == "der står mælk på bagsiden"
    d = _scan(som["mor"])
    assert d["result"] == "safe", "et gentjek afgør intet; det gør kun et menneske, der må svare"
    assert [(g["af"], g["mig"]) for g in d["gentjek"]] == [("dagplejer", False)] and _scan(som["dagplejer"])["gentjek"][0]["mig"]
    v = _koe(som["mor"])
    assert v["mangler"] == "gentjek" and v["svaret"] and v["gentjek"][0]["af"] == "dagplejer"
    # Åbnes den, bliver den på listen
    _scan(som["mor"])
    assert _koe(som["mor"])["mangler"] == "gentjek"


def test_intet_til_fremmede(som):
    _bed(som["dagplejer"], "hemmeligt")
    d = _scan(som["anonym"])
    assert d["gentjek"] == [] and "hemmeligt" not in str(d)
    rk = [v for v in som["anonym"].get("/api/soeg?q=kiks&allergens=maelkeprotein").json()["varer"] if v["ean"] == EAN]
    assert rk[0]["gentjek"] is False
    rk = [v for v in som["dagplejer"].get("/api/soeg?q=kiks&allergens=maelkeprotein").json()["varer"] if v["ean"] == EAN]
    assert rk[0]["gentjek"] is True
    assert next(v for v in som["dagplejer"].get("/api/kopi").json()["varer"] if v["ean"] == EAN)["gentjek"] is True


def test_kun_en_besvaret_vare(som):
    assert _bed(som["dagplejer"], ean=NY).status_code == 409
    assert _bed(som["dagplejer"], ean="5700000009999").status_code == 404
    assert _bed(som["dagplejer"], "x" * 201).status_code == 422


def test_svaret_er_rigtigt(som):
    n = _bed(som["dagplejer"]).json()["gentjek"][0]["id"]
    assert som["far"].delete(f"/api/products/{EAN}/gentjek?til={n}").json()["gentjek"] == []
    assert _koe(som["far"]) is None and _scan(som["far"])["result"] == "safe"


def test_et_nyt_svar_lukker_det_hun_saa_men_ikke_et_der_kom_imens(som):
    n = _bed(som["dagplejer"], "mælk").json()["gentjek"][0]["id"]
    _bed(som["mor"], "også æg")
    assert som["far"].post(f"/api/products/{EAN}/confirm", json={
        "verdicts": {**som["alt"], "maelkeprotein": "contains"}, "gentjek": n}).status_code == 200
    assert [g["tekst"] for g in _scan(som["far"])["gentjek"]] == ["også æg"]
    # En gammel side, der ikke kender til dem, lukker intet
    som["far"].post(f"/api/products/{EAN}/confirm", json={"verdicts": som["alt"]})
    assert len(_scan(som["far"])["gentjek"]) == 1


def test_dagplejeren_kan_kun_traekke_sit_eget_tilbage(som):
    n = _bed(som["mor"], "mors").json()["gentjek"][0]["id"]
    _bed(som["dagplejer"], "mit")
    som["dagplejer"].delete(f"/api/products/{EAN}/gentjek?til={n + 5}")
    assert [g["tekst"] for g in _scan(som["mor"])["gentjek"]] == ["mors"]


def test_skriver_hun_igen_er_der_stadig_kun_eet_og_det_er_nyt(som):
    a = _bed(som["dagplejer"], "a").json()["gentjek"][0]["id"]
    g = _bed(som["dagplejer"], "b").json()["gentjek"]
    assert [x["tekst"] for x in g] == ["b"] and g[0]["id"] > a


def test_de_andre_faar_besked_og_ikke_hun_selv(som, monkeypatch):
    sendt = []
    monkeypatch.setattr(b, "send", lambda modt, indhold: sendt.append((modt.user_id, indhold)) or "sendt")
    assert EAN not in m._venter_paa_svar(SessionLocal(), 1)
    _bed(som["dagplejer"], "mælk")
    with SessionLocal() as db:
        v = db.scalars(select(Varsel)).all()
        assert [x.product_ean for x in v] == [EAN]
        assert EAN in m._venter_paa_svar(db, v[0].household_id), "ellers blev beskeden aldrig sendt"


def test_fjern_og_slet_tager_det_med(som):
    n = _bed(som["dagplejer"]).json()["gentjek"][0]["id"]
    _bed(som["far"], "kom imens")
    som["mor"].post(f"/api/queue/{EAN}/fjern?til={n}")
    assert [g["tekst"] for g in _koe(som["mor"])["gentjek"]] == ["kom imens"], "det har hun ikke set"
    som["mor"].post(f"/api/queue/{EAN}/fjern?til={n + 1}")
    assert _koe(som["mor"]) is None and _scan(som["mor"])["gentjek"] == []
    _bed(som["dagplejer"])
    assert _koe(som["mor"]), "et nyt spørgsmål kommer frem igen"
    som["mor"].delete(f"/api/products/{EAN}")
    with SessionLocal() as db:
        assert not db.scalars(select(Gentjek).where(Gentjek.product_ean == EAN)).all()
