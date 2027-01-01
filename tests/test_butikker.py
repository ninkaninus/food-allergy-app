"""Hvor kan varen købes (0.77.0)? Kun til at handle efter: det må aldrig røre en farve."""
import datetime as dt

import pytest

from app import butikker as b
from app import ocr_klient
from app.db import SessionLocal
from app.models import Product, User
import app.main as m

from test_gentjek import EAN, NY, som  # noqa: F401
from test_mappe import _mappe, _svar, forsider, ren  # noqa: F401
from test_personer import M, hus  # noqa: F401


def _paa(c, ean=EAN):
    return c.get(f"/api/scan/{ean}", params={"allergens": M}).json()["product"]["butikker"]


@pytest.mark.parametrize("maerke, tekst, ud", [
    ("REMA 1000", "", {"REMA 1000"}), ("Opdigtet, Rema 1000", "", {"REMA 1000"}), (None, "Produceret for REMA 1000. www.rema1000.dk", {"REMA 1000"}),
    (None, "REMA 1OOO", {"REMA 1000"}), (None, "remad 1000 g", set()), ("Änglamark", "", {"Coop"}), (None, "Coop Danmark A/S", {"Coop"}),
    (None, "Produceret af Opdigtet A/S,\nDanmark for Netto, netto.dk", {"Netto"}), (None, "Produceret i Danmark for:\nNetto, DK-4600 Køge", {"Netto"}),
    (None, "Deutschland für Netto ApS & Co. KG", {"Netto"}), (None, "NETTOVÆGT: 400 g\nNetto: 400 g\nNETTO 400 g", set()), (None, "vægt for netto 100 g", set()), (None, "400 g netto. De bedste", set()), (None, "400 g netto. DK-ØKO-100", set()), (None, "www.netto.dk", {"Netto"}), (None, "netto. dk", {"Netto"}),
    (None, "Fremstillet for Coop af Opdigtet A/S", {"Coop"}), (None, "COOPERL ARC", set()), (None, "et budget på 100 kr", set()), ("Budget", "", {"Salling"}), (None, "Produceret for Salling Group A/S", {"Salling"}), (None, "for føtex", {"føtex"}), (None, "Produceret for føtex og Bilka", {"føtex", "Bilka"}), (None, "for Bilka, føtex", {"føtex", "Bilka"}), (None, "", set()), ("", "First Price", {"MENY", "SPAR", "Min Købmand"}),
])
def test_kaedens_eget_navn_paa_pakken(maerke, tekst, ud):
    assert b.paa_pakken(maerke, [tekst]) == ud and ud <= set(b.BUTIKKER)


def test_alle_de_kendte_maerker_peger_paa_en_butik():
    assert {x for v in [*b.MAERKER.values(), *(y for _, y in b.PAA_PAKKEN)] for x in v} <= set(b.BUTIKKER)


def test_den_midlertidige_udloeber_og_den_faste_gaelder_igen():
    nu = dt.datetime(2027, 1, 1, 12)
    assert b.gaelder("Netto", nu + dt.timedelta(minutes=1), "Lidl", nu) == ("Netto", True)
    assert b.gaelder("Netto", nu, "Lidl", nu) == ("Lidl", False) and b.gaelder(None, None, None, nu) == (None, False)


def test_scannet_i_butikken(hus, ren):  # noqa: F811
    c = hus["mor"]
    assert _paa(c) == [] and c.post(f"/api/products/{EAN}/scannet").json() == {"butikker": [], "sat": None}
    assert c.put("/api/butik", json={"fast": "Lidl"}).json()["fast"] == "Lidl"
    assert c.post(f"/api/products/{EAN}/scannet").json()["sat"] == "Lidl"
    r = c.put("/api/butik", json={"nu": "Netto"}).json()
    assert (r["fast"], r["nu"]) == ("Lidl", "Netto") and r["nu_til"].endswith("Z")
    assert c.post(f"/api/products/{EAN}/scannet").json()["butikker"] == ["Netto", "Lidl"], "begge steder"
    c.put("/api/butik", json={"nu": None})
    c.put("/api/butik", json={"fast": "Bilka"})
    assert c.post(f"/api/products/{EAN}/scannet").json() == {"butikker": ["Netto", "Lidl"], "sat": None}, "den faste er kun et gæt"
    with SessionLocal() as db:
        u = db.query(User).filter(User.email.like("gentjek-mor%")).one()
        u.butik_nu, u.butik_nu_til = "Kvickly", dt.datetime(2020, 1, 1)
        db.commit()
    assert c.get("/api/butik").json()["nu"] is None and c.post(f"/api/products/{NY}/scannet").json()["sat"] == "Bilka"


def test_en_helt_ny_vare_faar_butikken_med_sit_foerste_billede(hus, ren):  # noqa: F811
    import io

    from PIL import Image
    from sqlalchemy import delete

    from app.models import ProductPhoto, ReviewItem
    c, ud = hus["mor"], io.BytesIO()
    Image.new("RGB", (900, 900), "white").save(ud, "JPEG")
    c.put("/api/butik", json={"nu": "Netto"})
    send = lambda ean, **q: c.post(f"/api/products/{ean}/foto", params={"slags": "front", **q}, files={"image": ("x.jpg", ud.getvalue(), "image/jpeg")}).json()["ok"]  # noqa: E731
    nye = ("5700000077101", "5700000077102")
    try:
        assert send(nye[0]) and send(nye[1], alder=7200) and send(EAN)
        with SessionLocal() as db:
            assert m._butikker(db, [*nye, EAN]) == {nye[0]: ["Netto"], nye[1]: [], EAN: []}, "ikke et gammelt billede, og ikke en kendt vare"
    finally:
        with SessionLocal() as db:
            for t in (ProductPhoto, ReviewItem):
                db.execute(delete(t).where(t.product_ean.in_((*nye, EAN))))
            db.execute(delete(Product).where(Product.ean.in_(nye)))
            db.commit()


def test_det_et_menneske_tager_af_bliver_af(hus, forsider, ren, monkeypatch):  # noqa: F811
    c = hus["mor"]
    monkeypatch.setattr(ocr_klient, "raa_tekst", lambda f: "Produceret for REMA 1000" if EAN in f.name else "")
    assert _paa(c) == ["REMA 1000"] and _paa(c, NY) == []
    assert c.post(f"/api/products/{EAN}/butik", json={"butik": "REMA 1000", "med": False}).json()["butikker"] == []
    c.put("/api/butik", json={"nu": "REMA 1000"})
    assert c.post(f"/api/products/{EAN}/scannet").json()["butikker"] == []
    assert c.post(f"/api/products/{EAN}/butik", json={"butik": "REMA 1000"}).json()["butikker"] == ["REMA 1000"]


def test_butikken_roerer_ikke_dommen(hus, forsider, ren):  # noqa: F811
    c = hus["mor"]
    hent = lambda: {k: v for k, v in c.get(f"/api/scan/{EAN}", params={"allergens": M}).json().items() if k in ("result", "allergens", "personer")}  # noqa: E731
    _svar(c, **{M: "free"})
    foer = hent()
    c.post(f"/api/products/{EAN}/butik", json={"butik": "Netto"})
    assert hent() == foer and _mappe(c)[0]["varer"] == {EAN} and next(v for v in _mappe(c)[1]["varer"] if v["ean"] == EAN)["butikker"] == ["Netto"]


def test_en_ny_butik_koster_ikke_et_ark():
    from app import mappe as mp
    v = {"ean": "1", "navn": "A", "maerke": None, "mini_url": "/1", "gruppe": "Brød", "loes": False, "butikker": []}
    assert mp.aftryk([v]) == mp.aftryk([{**v, "butikker": ["Netto"]}]) != mp.aftryk([{**v, "mini_url": "/2"}])


def test_hvem_maa_og_hvad(hus, ren):  # noqa: F811
    for kald in (lambda c: c.get("/api/butik"), lambda c: c.put("/api/butik", json={"fast": "Netto"}), lambda c: c.post(f"/api/products/{EAN}/scannet"),
                 lambda c: c.post(f"/api/products/{EAN}/butik", json={"butik": "Netto"})):
        assert kald(hus["anonym"]).status_code == 401 and kald(hus["dagplejer"]).status_code == 200
    assert hus["anonym"].get(f"/api/scan/{EAN}", params={"allergens": M}).json()["product"]["butikker"] is None, "hvor familien handler, er ikke for alle"
    c = hus["mor"]
    assert c.post(f"/api/products/{EAN}/butik", json={"butik": "<b>x"}).status_code == 400 and c.put("/api/butik", json={"nu": "x"}).status_code == 400
    assert c.post("/api/products/5709999999999/scannet").status_code == 404


def test_butikken_kan_soeges(hus, forsider, ren):  # noqa: F811
    c = hus["mor"]
    c.post(f"/api/products/{EAN}/butik", json={"butik": "Netto"})
    c.post(f"/api/products/{NY}/butik", json={"butik": "REMA 1000"})
    def soeg(k=c, **q):
        d = k.get("/api/soeg", params={"allergens": M, "limit": 200, **q}).json()
        return {v["ean"] for v in d["varer"]} & {EAN, NY}, d
    assert soeg(butik="Netto")[0] == {EAN} and soeg(q="kiks netto")[0] == {EAN} and soeg(q="rema")[0] == {NY} and soeg(q="kiks")[0] == {EAN, NY}
    d = soeg(butik="Netto")[1]
    assert {(b["navn"], b["antal"]) for b in d["facetter"]["butik"]} >= {("Netto", 1), ("REMA 1000", 1)}, "de andre kan stadig vælges"
    assert next(v for v in c.get("/api/kopi").json()["varer"] if v["ean"] == EAN)["butikker"] == ["Netto"], "også uden signal"
    ud = soeg(hus["anonym"], butik="Netto")
    assert ud[0] == {EAN, NY} and ud[1]["facetter"]["butik"] == [] and not any(v["butikker"] for v in ud[1]["varer"])
    assert soeg(hus["anonym"], q="netto")[0] == set(), "en gæst kan heller ikke gætte sig frem"
    c.post(f"/api/products/{EAN}/butik", json={"butik": "Helsekost"})
    c.post(f"/api/products/{NY}/butik", json={"butik": "SuperBrugsen"})
    assert soeg(q="ost")[0] == set() == soeg(q="rug")[0], "»ost« er ikke Helsekost, og »rug« er ikke SuperBrugsen"
    assert soeg(q="helse")[0] == {EAN} and soeg(q="brugsen")[0] == {NY} and soeg(q="rema 1000")[0] == {NY} == soeg(q="rema1000")[0]


def test_kaedens_egne_varer_er_med_i_alle_dens_butikker(hus, forsider, ren):  # noqa: F811
    c = hus["mor"]
    c.post(f"/api/products/{EAN}/butik", json={"butik": "Coop"})
    c.post(f"/api/products/{NY}/butik", json={"butik": "Netto"})
    def soeg(**q):
        d = c.get("/api/soeg", params={"allergens": M, "limit": 200, **q}).json()
        return {v["ean"] for v in d["varer"]} & {EAN, NY}, {b["navn"]: b["antal"] for b in d["facetter"]["butik"]}
    for b in ("SuperBrugsen", "Kvickly", "365discount", "Coop"):
        ud, antal = soeg(butik=b)
        assert ud == {EAN} and antal[b] == 1, b
    assert soeg(q="kiks superbrugsen")[0] == {EAN} and soeg(butik="Netto")[0] == {NY} == soeg(butik="Salling")[0], "kæden viser alle sine butikker"
    assert soeg(butik="føtex")[0] == set() and "føtex" not in soeg()[1], "Nettos egne varer er ikke i føtex"
    c.post(f"/api/products/{EAN}/butik", json={"butik": "Salling"})
    assert all(EAN in soeg(butik=b)[0] for b in ("Netto", "føtex", "Bilka"))


def test_et_nej_til_en_butik_gaelder_ogsaa_naar_appen_siger_kaeden(hus, forsider, ren):  # noqa: F811
    """I 0.78.0 stod der »føtex, Bilka« på Sallings egne varer, og føtex kunne tages af."""
    c = hus["mor"]
    with SessionLocal() as db:
        foer, db.get(Product, EAN).brand = db.get(Product, EAN).brand, "Salling"
        db.commit()
    def soeg(**q):
        return EAN in {v["ean"] for v in c.get("/api/soeg", params={"allergens": M, "limit": 200, **q}).json()["varer"]}
    def saet(butik, med):
        return c.post(f"/api/products/{EAN}/butik", json={"butik": butik, "med": med}).json()["butikker"]
    try:
        assert saet("føtex", False) == ["Netto", "Bilka"]
        assert not soeg(butik="føtex") and not soeg(q="kiks føtex") and soeg(butik="Bilka") and soeg(butik="Salling")
        assert saet("Salling", True) == ["Salling"] and soeg(butik="føtex"), "hele kæden er valgt bagefter"
        assert saet("Salling", False) == [] and not soeg(butik="Netto")
    finally:
        with SessionLocal() as db:
            db.get(Product, EAN).brand = foer
            db.commit()


def test_paa_papiret_staar_butikkerne_og_ikke_kaeden(hus, forsider, ren):  # noqa: F811
    assert b.paa_papir(["Coop", "Lidl"]) == ["365discount", "SuperBrugsen", "Kvickly", "Lidl"] and b.paa_papir([]) == []
    _svar(hus["mor"], **{M: "free"})
    hus["mor"].post(f"/api/products/{EAN}/butik", json={"butik": "Salling"})
    assert next(v for v in _mappe(hus["mor"])[1]["varer"] if v["ean"] == EAN)["butikker"] == ["Netto", "føtex", "Bilka"]


def test_begge_sider_har_de_samme_kaeder():
    import json
    import re
    from pathlib import Path
    side = (Path(m.__file__).parent / "static" / "index.html").read_text(encoding="utf-8")
    assert json.loads(re.search(r"const KAEDER = (\{.*?\});", side)[1]) == {k: list(v) for k, v in b.KAEDER.items()}
    assert {x for k, v in b.KAEDER.items() for x in (k, *v)} <= set(b.BUTIKKER)


def test_slettes_varen_er_butikken_ogsaa_vaek(hus, ren):  # noqa: F811
    c, ean = hus["mor"], "5700000077001"
    with SessionLocal() as db:
        db.add(Product(ean=ean, navn_manuelt="Prøve"))
        db.commit()
    c.post(f"/api/products/{ean}/butik", json={"butik": "Netto"})
    assert c.delete(f"/api/products/{ean}").status_code == 200
    with SessionLocal() as db:
        assert m._butikker(db, [ean]) == {ean: []}
