"""Dagplejeren med børn fra to familier (0.65.0). Hvert barn dømmes KUN på sin egen families svar."""
import pytest
from sqlalchemy import delete, select

import app.main as m
from app.db import SessionLocal, default_household
from app.models import Gentjek, Household, Medlem, Person, PersonValg, Product, ReviewItem, User, Varsel

from test_familier import FREMMED, to  # noqa: F401
from test_gentjek import EAN, NY, PW, som  # noqa: F401
from test_personer import M, hus  # noqa: F401

AE = "aeg"


@pytest.fixture
def begge(to):  # noqa: F811
    """Dagplejeren hører til den første familie (mælk, spor er i orden) og hjælper også naboen (æg)."""
    with SessionLocal() as db:
        nabo = db.scalar(select(User).where(User.email == "fam-nabo@example.dk")).household_id
        dag = db.scalar(select(User).where(User.email == "gentjek-dagplejer@example.dk"))
        db.add(Medlem(user_id=dag.id, household_id=nabo))
        db.commit()
        to["nabo_hh"], to["dag_id"] = nabo, dag.id
    assert to["mor"].put("/api/personer/0", json={"navn": "A"}).status_code == 200
    assert to["nabo"].put("/api/personer/0", json={"navn": "B"}).status_code == 200
    yield to
    with SessionLocal() as db:
        db.execute(delete(Medlem))
        db.execute(delete(PersonValg))
        dag = db.get(User, to["dag_id"])
        dag.household_id, dag.active, dag.role = default_household(db).id, True, "contributor"
        db.commit()


def _svar(c, ean=EAN, **v):
    assert c.post(f"/api/products/{ean}/confirm", json={"verdicts": v}).status_code == 200


def _opslag(c, ean=EAN):
    t = c.get("/api/personer").json()
    q = {"allergens": ",".join(t["slugs"]), "spor": ",".join(f"{a}:{b}" for a, b in t["spor"].items())}
    d = c.get(f"/api/scan/{ean}", params=q).json()
    s = {v["ean"]: v["status"] for v in c.get("/api/soeg", params={**q, "limit": 200}).json()["varer"]}
    k = {v["ean"]: v["status"] for v in c.get("/api/kopi").json()["varer"]}
    assert s[ean] == k[ean] == d["result"], "de tre skærme skal sige det samme"
    return d["result"], {p["navn"]: p["result"] for p in d["personer"]}, d


def test_hvert_barn_paa_sin_egen_families_svar(begge):
    c = begge["dagplejer"]
    t = c.get("/api/personer").json()
    assert [(p["id"], p["navn"], p["valgt"]) for p in t["personer"]] == [(0, "A", True), (-begge["nabo_hh"], "B", True)] and t["slugs"] == [M, AE]
    assert t["personer"][1]["familie"] == FREMMED
    # A's familie svarer på BEGGE allergener. Det siger intet om B.
    _svar(begge["mor"], **{M: "free", AE: "free"})
    r, p, _ = _opslag(c)
    assert p == {"A": "safe", "B": "unverified"} and r != "safe"
    _svar(begge["nabo"], **{AE: "contains"})
    r, p, d = _opslag(c)
    assert (r, p) == ("unsafe", {"A": "safe", "B": "unsafe"}) and {a["slug"]: a["state"] for a in d["allergens"]} == {M: "free", AE: "contains"}
    _svar(begge["nabo"], **{AE: "free"})
    assert _opslag(c)[:2] == ("safe", {"A": "safe", "B": "safe"})


def test_naboens_nej_om_et_faelles_allergen_ses_kun_hos_naboen(begge):
    p = begge["nabo"].get("/api/profiles").json()[0]["id"]
    begge["nabo"].post(f"/api/profiles/{p}/allergens", json={"slug": M, "active": True, "severity": "spor_nej"})
    _svar(begge["mor"], **{M: "free"})
    _svar(begge["nabo"], **{M: "contains", AE: "free"})
    assert _opslag(begge["dagplejer"])[:2] == ("unsafe", {"A": "safe", "B": "unsafe"})
    _svar(begge["nabo"], **{M: "free", AE: "free"})
    # Hver med sit eget valg om spor: A's »i orden« og B's »også et nej« må ikke blandes.
    assert _opslag(begge["dagplejer"])[:2] == ("safe", {"A": "safe", "B": "safe"})
    # En telefon med et ældre valg får det strengeste.
    d = begge["dagplejer"].get(f"/api/scan/{EAN}", params={"allergens": f"{M},{AE}", "spor": f"{M}:spor_ok,{AE}:strict"}).json()
    assert d["result"] != "safe" or all(x["result"] == "safe" for x in d["personer"])


def test_hun_vaelger_hvem_der_er_der_i_dag(begge):
    c = begge["dagplejer"]
    _svar(begge["mor"], **{M: "free"})
    assert c.post("/api/personer/valg", json={"valgte": [0]}).status_code == 200
    assert _opslag(c)[:2] == ("safe", {})
    assert c.post("/api/personer/valg", json={"valgte": [-begge["nabo_hh"]]}).status_code == 200
    r, p, _ = _opslag(c)
    assert r != "safe" and set(p) == {"B"}


def _koe(c):
    return {v["ean"] for v in c.get("/api/queue").json()}


def test_en_ny_vare_kommer_paa_begges_liste_og_begge_faar_besked(begge):
    _opslag(begge["dagplejer"], NY)
    assert NY in _koe(begge["mor"]) and NY in _koe(begge["nabo"])
    with SessionLocal() as db:
        db.execute(delete(Varsel))
        db.execute(delete(ReviewItem).where(ReviewItem.product_ean == NY))
        db.commit()
    import io

    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (600, 600), "white").save(b, "JPEG")
    r = begge["dagplejer"].post(f"/api/products/{NY}/foto", files={"image": ("a.jpg", b.getvalue(), "image/jpeg")}, data={"slags": "front"})
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        assert set(db.scalars(select(Varsel.household_id).where(Varsel.product_ean == NY))) == {default_household(db).id, begge["nabo_hh"]}
    assert NY in _koe(begge["nabo"]) and NY in _koe(begge["mor"])
    begge["mor"].delete(f"/api/products/{NY}/foto/front/{r.json()['foto_id']}")


def test_uenig_gaar_til_den_familie_svaret_er_fra(begge):
    c = begge["dagplejer"]
    _svar(begge["mor"], **{M: "free"})
    _svar(begge["nabo"], **{AE: "free"})
    assert c.post(f"/api/products/{EAN}/gentjek", json={"tekst": "hm"}).status_code == 422, "aldrig et gæt"
    assert c.post(f"/api/products/{EAN}/gentjek", json={"tekst": "der står æg", "person": -begge["nabo_hh"]}).status_code == 200
    with SessionLocal() as db:
        assert db.scalars(select(Gentjek.household_id).where(Gentjek.product_ean == EAN)).all() == [begge["nabo_hh"]]
    assert "der står æg" not in str(begge["mor"].get(f"/api/scan/{EAN}?allergens={M}").json())
    assert len(_opslag(c)[2]["gentjek"]) == 1
    h = c.get(f"/api/products/{EAN}/historik").json()["historik"]
    assert {r["familie"] for r in h} >= {FREMMED} and len({r["familie"] for r in h}) == 2
    assert c.delete(f"/api/products/{EAN}/gentjek?til=0").json()["gentjek"] == []


def test_familierne_ser_ikke_hinanden_gennem_hende(begge):
    for c, andet in ((begge["mor"], "B"), (begge["nabo"], "A")):
        for sti in ("/api/personer", "/api/profiles", "/api/kopi", f"/api/scan/{EAN}?allergens={M},{AE}"):
            d = c.get(sti).json()
            navne = {p["navn"] for p in (d[0]["tjekker"] if isinstance(d, list) else d).get("personer", [])}
            assert andet not in navne, sti
    # En ikke-delt person hos naboen ser hun heller ikke.
    begge["nabo"].post("/api/personer", json={"navn": "Nabomor selv", "allergener": {"soja": "strict"}, "delt": False})
    assert "Nabomor selv" not in begge["dagplejer"].get("/api/personer").text


def test_hun_kan_ikke_svare_og_kontoen_kan_ikke_overtages(begge):
    dag = begge["dag_id"]
    assert begge["dagplejer"].post(f"/api/products/{EAN}/confirm", json={"verdicts": {M: "free"}}).status_code == 403
    assert begge["mor"].post(f"/api/auth/users/{dag}/rettigheder", json={"role": "curator"}).status_code == 409


NYKODE = "en-midlertidig-kode-fra-familien-5"


@pytest.mark.parametrize("hvem", ["mor", "nabo"])
def test_begge_familier_kan_nulstille_men_den_anden_siger_ja(begge, hvem):
    """Den, der nulstiller, kender koden. Så ser kontoen kun DERES barn, til den anden familie siger ja."""
    dag, anden = begge["dag_id"], {"mor": "nabo", "nabo": "mor"}[hvem]
    mit, andet = {"mor": ("A", "B"), "nabo": ("B", "A")}[hvem]
    assert begge["nabohjaelp"].post(f"/api/auth/users/{dag}/adgangskode", json={"password": NYKODE}).status_code == 403
    assert begge[hvem].post(f"/api/auth/users/{dag}/adgangskode", json={"password": NYKODE}).status_code == 200
    assert begge["dagplejer"].get("/api/personer").status_code == 401
    from fastapi.testclient import TestClient
    c = TestClient(m.app)
    try:
        assert c.post("/api/auth/login", json={"email": "gentjek-dagplejer@example.dk", "password": NYKODE}).status_code == 200
        assert begge[anden].post(f"/api/familie/hjaelpere/{dag}/ja").status_code == 409, "den midlertidige kender den anden familie også"
        assert c.post("/api/auth/vaelg-adgangskode", json={"password": NYKODE + "-min"}).status_code == 200
        d = c.get("/api/personer").json()
        assert [p["navn"] for p in d["personer"]] == [mit] and d["afventer"] == 1 and len(d["hos"]) == 1, "og det siges"
        if hvem == "mor":
            assert FREMMED not in str(d) + c.get("/api/kopi").text, "hvem hun ellers hjælper, er ikke deres sag"
        assert andet not in {p["navn"] for p in c.get("/api/kopi").json()["personer"]}
        h = begge[anden].get("/api/familie").json()["hjaelpere"]
        assert [(x["id"], x["afventer"]) for x in h] == [(dag, True)]
        assert begge[hvem].post(f"/api/familie/hjaelpere/{dag}/ja").status_code == 404, "ikke sig selv"
        assert begge[anden].post(f"/api/familie/hjaelpere/{dag}/ja").status_code == 200
        d = c.get("/api/personer").json()
        assert {p["navn"] for p in d["personer"]} == {"A", "B"} and d["afventer"] == 0 and all(p["valgt"] for p in d["personer"])
    finally:
        with SessionLocal() as db:
            from app.auth import hash_password
            u = db.get(User, dag)
            u.password_hash, u.midlertidig_til = hash_password(PW), None
            db.commit()


def test_stopper_den_ene_mens_den_anden_venter_aabnes_der_ikke_af_sig_selv(begge):
    dag = begge["dag_id"]
    assert begge["mor"].post(f"/api/auth/users/{dag}/adgangskode", json={"password": NYKODE}).status_code == 200
    assert begge["mor"].post(f"/api/auth/users/{dag}/rettigheder", json={"role": "ingen"}).status_code == 200
    with SessionLocal() as db:
        u = db.get(User, dag)
        assert (u.household_id, u.active) == (begge["nabo_hh"], False), "ellers kom den, der kender koden, ind hos naboen"
        assert u.password_hash is None, "og åbner naboen kontoen, er det gamle login stadig dødt"
        from app.auth import hash_password
        u.password_hash, u.midlertidig_til = hash_password(PW), None
        db.commit()


def test_faerdig_hos_den_ene_er_stadig_hos_den_anden(begge):
    assert begge["mor"].post(f"/api/auth/users/{begge['dag_id']}/rettigheder", json={"role": "ingen"}).status_code == 200
    assert begge["dagplejer"].get("/api/personer").status_code == 401, "logget ud, så telefonen ikke beholder A"
    c = begge["dagplejer"]
    assert c.post("/api/auth/login", json={"email": "gentjek-dagplejer@example.dk", "password": PW}).status_code == 200
    d = c.get("/api/personer").json()
    assert [p["navn"] for p in d["personer"]] == ["B"] and d["slugs"] == [AE]


def test_varen_i_stedet_er_sikker_for_begge(begge):
    with SessionLocal() as db:
        db.get(Product, EAN).navn_manuelt = "Smør"
        db.get(Product, NY).navn_manuelt = "Margarine"
        db.commit()
    _svar(begge["mor"], NY, **{M: "free", AE: "free"})
    q = f"/api/products/{EAN}/i-stedet?allergens={M},{AE}"
    assert NY not in {v["ean"] for v in begge["dagplejer"].get(q).json()["varer"]}
    _svar(begge["nabo"], NY, **{AE: "free"})
    assert NY in {v["ean"] for v in begge["dagplejer"].get(q).json()["varer"]}
    with SessionLocal() as db:
        assert db.scalar(select(Person.id).where(Person.navn == "B")) is not None


def test_valget_er_skiftet_paa_en_anden_telefon(begge):
    """To børn med den samme liste og hver sit svar: listen siger ikke, hvem telefonen viser, så det siger `hvem`."""
    p = begge["mor"].get("/api/profiles").json()[0]["id"]
    begge["mor"].post(f"/api/profiles/{p}/allergens", json={"slug": M, "active": True, "severity": "strict"})
    p = begge["nabo"].get("/api/profiles").json()[0]["id"]
    begge["nabo"].post(f"/api/profiles/{p}/allergens", json={"slug": M, "active": True, "severity": "strict"})
    begge["nabo"].post(f"/api/profiles/{p}/allergens", json={"slug": AE, "active": False})
    _svar(begge["mor"], **{M: "contains"})
    _svar(begge["nabo"], **{M: "free"})
    c, b = begge["dagplejer"], -begge["nabo_hh"]
    assert c.post("/api/personer/valg", json={"valgte": [b]}).status_code == 200
    q = {"allergens": M, "spor": f"{M}:strict"}
    assert c.get(f"/api/scan/{EAN}", params={**q, "hvem": str(b)}).json()["result"] == "safe"
    d = c.get(f"/api/scan/{EAN}", params={**q, "hvem": "0"}).json()        # telefonen viser stadig A
    assert d["result"] == "unsafe" and {x["navn"]: x["result"] for x in d["personer"]} == {"A": "unsafe", "B": "safe"}
    s = c.get("/api/soeg", params={**q, "hvem": "0", "limit": 200}).json()["varer"]
    assert {v["ean"]: v["status"] for v in s}[EAN] == "unsafe"
    assert c.get(f"/api/scan/{EAN}", params={**q, "hvem": "x,-,99999999999999,-0"}).status_code == 200
    # Et nummer, hun ikke må se, giver ingenting.
    assert begge["mor"].get(f"/api/scan/{EAN}", params={**q, "hvem": str(b)}).json()["personer"] == []


def test_flyttet_konto_begynder_forfra_med_hvem(begge):
    r = begge["nabo"].post("/api/personer", json={"navn": "C", "allergener": {AE: "strict"}, "delt": True}).json()
    c = begge["dagplejer"]
    assert c.post("/api/personer/valg", json={"valgte": [-begge["nabo_hh"], r["id"]]}).status_code == 200      # A er her ikke i dag
    assert begge["mor"].post(f"/api/auth/users/{begge['dag_id']}/rettigheder", json={"role": "ingen"}).status_code == 200
    c.post("/api/auth/login", json={"email": "gentjek-dagplejer@example.dk", "password": PW})
    assert {p["navn"]: p["valgt"] for p in c.get("/api/personer").json()["personer"]} == {"B": True, "C": True}


def test_skjul_varer_med_ser_paa_begge_familiers_svar(begge):
    _svar(begge["nabo"], jordbaer="contains")
    q = {"allergens": f"{M},{AE}", "limit": 200}
    assert EAN in {v["ean"] for v in begge["dagplejer"].get("/api/soeg", params=q).json()["varer"]}
    assert EAN not in {v["ean"] for v in begge["dagplejer"].get("/api/soeg", params={**q, "fri_for": "jordbaer"}).json()["varer"]}


def test_nyt_billede_af_ingredienserne_naar_ogsaa_den_der_har_svaret(begge):
    import io

    from PIL import Image
    _svar(begge["mor"], **{M: "free"})
    assert EAN not in _koe(begge["mor"])
    b = io.BytesIO()
    Image.new("RGB", (600, 600), "white").save(b, "JPEG")
    assert begge["nabo"].post(f"/api/products/{EAN}/foto", files={"image": ("a.jpg", b.getvalue(), "image/jpeg")}, data={"slags": "deklaration"}).status_code == 200
    assert EAN in _koe(begge["mor"])


def test_opvarmningen_tager_hver_families_liste(begge, capsys, monkeypatch):
    """Fra 0.65.0 fejlede den i stilhed ved hver start, og den første, der åbnede listen, betalte for det."""
    set_, rigtig = [], m._koen
    monkeypatch.setattr(m, "_koen", lambda db, hh_id: set_.append(hh_id) or rigtig(db, hh_id))
    m._varm_op()
    with SessionLocal() as db:
        assert set_ == list(db.scalars(select(Household.id).order_by(Household.id))) and len(set_) >= 2
    assert "fejlede" not in capsys.readouterr().out


def test_et_allergen_ingen_har_paa_listen_mere_forsvinder_ikke_stille(begge):
    """Telefonens liste er ældre end kontoens: det, der blev spurgt om, skal stadig stå i svaret."""
    _svar(begge["mor"], **{M: "free"})
    _svar(begge["nabo"], **{AE: "free"})
    d = begge["dagplejer"].get(f"/api/scan/{EAN}", params={"allergens": f"{M},{AE},sesam", "spor": f"{M}:strict,{AE}:strict,sesam:strict"}).json()
    assert {a["slug"] for a in d["allergens"]} == {M, AE, "sesam"} and d["result"] != "safe"
