"""Mappen på papir (0.76.0). Papir kan ikke rettes: kun det, der er grønt og uden tvivl, må med."""
import datetime as dt

import pytest
from sqlalchemy import delete

import app.main as m
from app.db import SessionLocal, default_household
from app.models import Product, ProductPhoto

from test_gentjek import EAN, NY, som  # noqa: F401
from test_personer import AE, M, _ny, _vaelg, hus  # noqa: F401
from test_familier import to  # noqa: F401
from test_to_familier import begge  # noqa: F401


@pytest.fixture
def forsider():
    def ryd():
        with SessionLocal() as db:
            db.execute(delete(ProductPhoto).where(ProductPhoto.fil.like("mappe-%")))
            db.commit()
    ryd()
    with SessionLocal() as db:
        foer = {e: db.get(Product, e).navn_manuelt for e in (EAN, NY)}
        for e in foer:
            db.get(Product, e).navn_manuelt = f"Kiks {e[-2:]}"
            db.add(ProductPhoto(household_id=default_household(db).id, product_ean=e, slags="front", fil=f"mappe-{e}.jpg", taget_at=dt.datetime(2020, 1, 1)))
        db.commit()
    yield
    ryd()
    with SessionLocal() as db:
        for e, n in foer.items():
            db.get(Product, e).navn_manuelt = n
        db.commit()


def _svar(c, ean=EAN, **v):
    r = c.post(f"/api/products/{ean}/confirm", json={"verdicts": v})
    assert r.status_code == 200, r.text


def _mappe(c, person=0):
    r = c.get("/api/mappe", params={"person": person})
    assert r.status_code == 200, r.text
    d = r.json()
    return {k: {v["ean"] for v in d[k]} & {EAN, NY} for k in ("varer", "tvivl", "mangler")}, d


def test_kun_de_groenne(hus, forsider):  # noqa: F811
    c = hus["mor"]
    assert _mappe(c)[0]["varer"] == set(), "ubesvaret er ikke grøn"
    _svar(c, **{M: "free"})
    _svar(c, NY, **{M: "contains"})
    k, d = _mappe(c)
    assert k == {"varer": {EAN}, "tvivl": set(), "mangler": set()} and len(d["allergener"]) == 1
    assert dt.datetime.strptime(d["dato"], "%Y-%m-%dT%H:%M:%SZ"), "telefonen skal kunne læse datoen"
    groenne = {v["ean"] for v in c.get("/api/soeg", params={"allergens": M, "spor": f"{M}:spor_ok", "status": "safe", "limit": 200}).json()["varer"]}
    assert {v["ean"] for n in ("varer", "tvivl", "mangler") for v in d[n]} == groenne, "præcis de grønne i »Find vare«"


def test_den_er_regnet_ud_for_den_valgte_og_ikke_for_den_der_tjekkes_for(hus, forsider):  # noqa: F811
    c = hus["mor"]
    b = _ny(c, "B", {AE: "strict"})
    _svar(c, **{M: "free"})
    assert _mappe(c, 0)[0]["varer"] == {EAN} and _mappe(c, b)[0]["varer"] == set()
    _vaelg(c, b)            # skærmen viser B nu; barnets mappe er den samme
    assert _mappe(c, 0)[0]["varer"] == {EAN} and _mappe(c, b)[0]["varer"] == set()
    _svar(c, NY, **{AE: "free"})
    assert _mappe(c, b)[0]["varer"] == {NY} and _mappe(c, b)[1]["navn"] == "B"


def test_er_nogen_i_tvivl_er_den_ikke_med(hus, forsider):  # noqa: F811
    _svar(hus["mor"], **{M: "free"})
    assert hus["dagplejer"].post(f"/api/products/{EAN}/gentjek", json={"tekst": "der står mælk"}).status_code == 200
    k, _ = _mappe(hus["mor"])
    assert k["varer"] == set() and k["tvivl"] == {EAN}


def test_uden_billede_af_forsiden_siges_den_i_stedet(hus, forsider):  # noqa: F811
    _svar(hus["mor"], **{M: "free"})
    with SessionLocal() as db:
        db.execute(delete(ProductPhoto).where(ProductPhoto.product_ean == EAN))
        db.commit()
    k, _ = _mappe(hus["mor"])
    assert k["varer"] == set() and k["mangler"] == {EAN}


def test_hvert_barn_paa_sin_egen_families_svar(begge, forsider):  # noqa: F811
    _svar(begge["mor"], **{M: "free", AE: "free"})
    c = begge["dagplejer"]
    assert _mappe(c, 0)[0]["varer"] == {EAN}
    assert _mappe(c, -begge["nabo_hh"])[0]["varer"] == set(), "den ene families svar siger intet om det andet barn"
    _svar(begge["nabo"], NY, **{AE: "free"})
    assert _mappe(c, -begge["nabo_hh"])[0]["varer"] == {NY} and _mappe(c, 0)[0]["varer"] == {EAN}


def test_hvem_maa(hus):  # noqa: F811
    assert hus["anonym"].get("/api/mappe").status_code == 401
    skjult = _ny(hus["mor"], "C", {AE: "strict"}, delt=False)
    assert hus["dagplejer"].get("/api/mappe", params={"person": skjult}).status_code == 404
    assert hus["mor"].get("/api/mappe", params={"person": 999999}).status_code == 404
    assert hus["dagplejer"].get("/api/mappe").headers["cache-control"] == "no-store"


def test_uden_en_allergi_er_der_ingen_mappe(hus, monkeypatch):  # noqa: F811
    monkeypatch.setattr(m, "_husets_slugs", lambda db, hh: [])
    assert hus["mor"].get("/api/mappe").status_code == 400


def test_siger_en_anden_familie_at_den_indeholder_det_er_den_ikke_med(begge, forsider):  # noqa: F811
    """På skærmen står det på selve varen: »Se på pakken igen«. Det kan papir ikke."""
    _svar(begge["mor"], **{M: "free"})
    _svar(begge["nabo"], **{M: "contains"})
    k, _ = _mappe(begge["mor"])
    assert k["varer"] == set() and k["tvivl"] == {EAN}
    _svar(begge["nabo"], **{M: "free"})
    assert _mappe(begge["mor"])[0]["varer"] == {EAN}


def test_et_billede_af_ingredienserne_der_er_nyere_end_svaret(hus, forsider):  # noqa: F811
    _svar(hus["mor"], **{M: "free"})
    with SessionLocal() as db:
        db.add(ProductPhoto(household_id=default_household(db).id, product_ean=EAN, slags="deklaration", fil="mappe-ny.jpg",
                            taget_at=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(seconds=1)))
        db.commit()
    k, _ = _mappe(hus["mor"])
    assert k["varer"] == set() and k["tvivl"] == {EAN}, "ingen har set på det endnu"


def test_det_siges_hvilke_spor_der_er_i_orden(hus, forsider):  # noqa: F811
    c = hus["mor"]
    b = _ny(c, "B", {AE: "spor_ok", M: "strict"})
    d = _mappe(c, b)[1]
    assert len(d["allergener"]) == 2 and d["spor_ok"] == [m.RULES.allergens[AE]["meta"]["name_da"]]
