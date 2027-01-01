"""Mappen på papir (0.76.0). Papir kan ikke rettes: kun det, der er grønt og uden tvivl, må med."""
import datetime as dt

import pytest
from sqlalchemy import delete, update

import app.main as m
from app.db import SessionLocal, default_household
from app.models import MappeArk, Product, ProductButik, ProductPhoto, User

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


def _skriv(c, d, person=0, **mere):
    ark = [{k: a[k] for k in ("fane", "nr", "eans", "aftryk")} for a in d["ark"]]
    r = c.post("/api/mappe/skrevet", json={"person": person, "ark": [*ark, {"fane": "", "nr": 0, "eans": [], "aftryk": d["forside"]["aftryk"]}], **mere})
    assert r.status_code == 200, r.text


def _andet(d):
    return [(a["fane"], a["nr"]) for a in d["ark"] if a["ny"] or a["vaek"] or a["nye"] or a["rettet"]]


@pytest.fixture
def ren():
    def ryd():
        with SessionLocal() as db:
            db.execute(delete(MappeArk))
            db.execute(delete(ProductButik))
            db.execute(update(User).values(butik=None, butik_nu=None, butik_nu_til=None))
            db.commit()
    ryd()
    yield
    ryd()


def test_kun_det_ark_der_er_aendret_skal_skiftes(hus, forsider, ren):  # noqa: F811
    c = hus["mor"]
    _svar(c, **{M: "free"})
    d = _mappe(c)[1]
    assert d["forside"]["ny"] and all(a["ny"] for a in d["ark"])
    _skriv(c, d, hele=True)
    d = _mappe(c)[1]
    assert not _andet(d) and not d["forside"]["ny"] and not d["forside"]["rettet"], "intet er ændret"
    _svar(c, NY, **{M: "free"})
    d = _mappe(c)[1]
    assert len(_andet(d)) == 1 and [n for a in d["ark"] for n in a["nye"]] == [f"Kiks {NY[-2:]}"]


def test_en_vare_der_ikke_er_groen_mere_skal_ud_af_mappen(hus, forsider, ren):  # noqa: F811
    c = hus["mor"]
    _svar(c, **{M: "free"})
    _skriv(c, _mappe(c)[1], hele=True)
    assert c.get("/api/mappe/ud").json() == []
    _svar(c, **{M: "contains"})
    (ud,) = c.get("/api/mappe/ud").json()
    assert [a["vaek"] for a in ud["ark"]] == [[f"Kiks {EAN[-2:]}"]]
    d = _mappe(c)[1]
    _skriv(c, d)
    assert c.get("/api/mappe/ud").json() == [], "taget ud"
    assert hus["dagplejer"].get("/api/mappe/ud").status_code == 403 and hus["anonym"].get("/api/mappe/ud").status_code == 401


def test_hver_familie_og_hvert_barn_har_sin_egen_mappe(begge, forsider, ren):  # noqa: F811
    _svar(begge["mor"], **{M: "free"})
    _svar(begge["nabo"], **{AE: "free"})
    c, nabo = begge["dagplejer"], -begge["nabo_hh"]
    _skriv(c, _mappe(c, 0)[1], 0, hele=True)
    assert not _andet(_mappe(begge["mor"], 0)[1]), "den samme mappe, set fra familien selv"
    assert _mappe(c, nabo)[1]["forside"]["ny"] and _mappe(begge["nabo"], 0)[1]["forside"]["ny"]
    assert begge["mor"].post("/api/mappe/skrevet", json={"person": nabo, "ark": []}).status_code == 404


def test_hukommelsen_kan_ikke_saette_noget_paa_papiret(hus, forsider, ren):  # noqa: F811
    c = hus["mor"]
    _svar(c, NY, **{M: "contains"})
    assert c.post("/api/mappe/skrevet", json={"ark": [{"fane": "Kiks og kager", "nr": 1, "eans": [NY, "1" * 13], "aftryk": "x"}]}).status_code == 200
    k, d = _mappe(c)
    assert NY not in k["varer"] and all(NY not in a["eans"] for a in d["ark"])


def _v(n, gruppe="Brød", **mere):
    return {"ean": str(n), "navn": f"Vare {n:03}", "maerke": None, "mini_url": f"/{n}", "gruppe": gruppe, "loes": False, "butikker": [], **mere}


def _husk(ark):
    ud = {}
    for a in ark:
        if not a["tomt"]:
            ud.setdefault(a["fane"], {})[a["nr"]] = {"eans": a["eans"], "navne": [f"n{e}" for e in a["eans"]], "aftryk": a["aftryk"], "at": "t"}
    return ud


def test_varerne_bliver_paa_deres_ark():
    """Tilfældige ændringer: hver vare står præcis ét sted, og et ark, intet er sket med, skal ikke skiftes."""
    import random

    from app import mappe as mp
    r = random.Random(7)
    varer, skrevet = [_v(n) for n in range(30)], {}
    for nr in range(200):
        ark = mp.ark(varer, skrevet, ["Brød", "Pålæg", mp.LOESE])
        assert sorted(e for a in ark for e in a["eans"]) == sorted(v["ean"] for v in varer)
        assert all(len(a["eans"]) <= mp.PR_ARK for a in ark if a["fane"] != mp.LOESE) and len({(a["fane"], a["nr"]) for a in ark}) == len(ark)
        skrevet = _husk(ark)
        assert not any(a["ny"] or a["vaek"] or a["nye"] or a["rettet"] or a["tomt"] for a in mp.ark(varer, skrevet, []))
        varer = [v for v in varer if r.random() > .05] + [_v(1000 * (nr + 1) + i, r.choice(["Brød", "Pålæg"]), loes=r.random() < .2) for i in range(r.randrange(4))]
    en = mp.ark([_v(n) for n in range(30)], {}, [])
    nyt = mp.ark([_v(n) for n in range(30) if n != 3] + [_v(99)], _husk(en), [])
    assert [(a["nr"], a["vaek"], a["nye"]) for a in nyt if a["vaek"] or a["nye"]] == [(1, ["n3"], ["Vare 099"])], "den nye tager den gamles plads"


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


def test_skrevet_ud_men_aldrig_svaret_paa_om_siden_kom_i_mappen(hus, forsider, ren):  # noqa: F811
    """Ellers sagde appen intet om en vare, der sidder på papir hos en anden, fordi ingen trykkede »Ja«."""
    c = hus["mor"]
    _svar(c, **{M: "free"})
    _skriv(c, _mappe(c)[1], maaske=True)
    d = _mappe(c)[1]
    assert d["forside"]["ny"] and c.get("/api/mappe/ud").json() == [], "mappen er stadig ikke lavet"
    _svar(c, **{M: "contains"})
    assert [a["vaek"] for a in c.get("/api/mappe/ud").json()[0]["ark"]] == [[f"Kiks {EAN[-2:]}"]]


def test_en_hjaelper_kan_ikke_slette_foraeldrenes_advarsel(hus, forsider, ren):  # noqa: F811
    c, h = hus["mor"], hus["dagplejer"]
    _svar(c, **{M: "free"})
    _skriv(c, _mappe(c)[1], hele=True)
    _svar(c, **{M: "contains"})
    foer = c.get("/api/mappe/ud").json()
    assert foer and h.post("/api/mappe/skrevet", json={"person": 0, "hele": True, "ark": []}).status_code == 200
    assert c.get("/api/mappe/ud").json() == foer


def test_en_vare_der_skifter_slags_er_stadig_groen():
    v = {"ean": "1", "navn": "A", "maerke": None, "mini_url": "x", "loes": False, "gruppe": "Brød"}
    foer = {"Kiks": {1: {"eans": ["1"], "navne": ["A"], "aftryk": "a", "at": "t"}}}
    a = {x["fane"]: x for x in m.mappen.ark([v], foer, ["Brød", "Kiks"])}
    assert a["Kiks"]["vaek"] == [] and a["Kiks"]["rettet"] and a["Kiks"]["tomt"] and a["Brød"]["ny"]


def test_maerkelige_sider_afvises(hus):  # noqa: F811
    for a in ({"fane": "x", "nr": 1, "aftryk": ""}, {"fane": "Brød", "nr": 1, "aftryk": "<b>"}, {"fane": "Brød", "nr": -1, "aftryk": ""}):
        assert hus["mor"].post("/api/mappe/skrevet", json={"person": 0, "ark": [a]}).status_code in (400, 422)
