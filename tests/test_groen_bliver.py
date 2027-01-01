"""
En bekræftet vare bliver ved med at være grøn (0.27.1).

Var i drift: familien tastede deklarationen af pakken og bekræftede. Efter 14
dage hentede et opslag OFF's liste, som var skrevet anderledes, erstattede
familiens tekst og tog det grønne væk — også på en vare, OFF ikke havde rørt
siden 2021. Familiens beslutning: kun et nyt allergen i sættet må kræve et nyt
svar. Undtagelsen er en liste, der NÆVNER allergenet.
"""
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import app.main as m
from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.matcher import ingredients_hash
from app.models import Product, ProductIngredient, ReviewItem, User, Verdict
from app.off import Lookup

EAN, MAIL, PW = "5700000000901", "groen@example.dk", "korrekt-hest-batteri-haefteklamme"
A = "maelkeprotein,aeg"
VORES = "Majs (87%), vand og salt"
OFFS = "87,3 % majs, 12,3 % vand, salt."


def _ryd(db):
    for model in (Verdict, ReviewItem, ProductIngredient):
        for r in db.scalars(select(model).where(model.product_ean == EAN)):
            db.delete(r)
    db.flush()
    if (p := db.get(Product, EAN)) is not None:
        db.delete(p)
    db.commit()


class Vare:
    """Én vare, én curator, og en OFF, der svarer det, testen siger."""

    def __init__(self, c):
        self.c, self.liste, self.tags, self.spor = c, OFFS, [], []

    def off(self, liste, tags=(), spor=()):
        self.liste, self.tags, self.spor = liste, list(tags), list(spor)

    def scan(self, senere=False, allergener=A):
        if senere:
            with SessionLocal() as db:
                db.get(Product, EAN).fetched_at = dt.datetime(2020, 1, 1)
                db.commit()
        r = self.c.get(f"/api/scan/{EAN}?allergens={allergener}")
        assert r.status_code == 200
        return r.json()

    def bekraeft(self, tekst=VORES, aftryk=None, **domme):
        r = self.c.post(f"/api/products/{EAN}/confirm", json={
            "verdicts": domme or {"maelkeprotein": "free", "aeg": "free"},
            "ingredients_text": tekst, "aftryk": aftryk})
        assert r.status_code == 200


@pytest.fixture
def vare(monkeypatch):
    init_db()
    with SessionLocal() as db:
        _ryd(db)
        if not db.scalar(select(User).where(User.email == MAIL)):
            db.add(User(household_id=default_household(db).id, email=MAIL, name="G",
                        password_hash=hash_password(PW), role="curator"))
            db.commit()
    c = TestClient(m.app)
    assert c.post("/api/auth/login", json={"email": MAIL, "password": PW}).status_code == 200
    v = Vare(c)

    async def hent(ean, timeout=8.0):
        return Lookup(found=True, error=None, name="Majs", brand=None, quantity=None,
                      image_url=None, ingredients_text=v.liste, ingredients_lang="da",
                      ingredients=[], off_allergen_tags=v.tags, off_trace_tags=v.spor)

    monkeypatch.setattr(m.off, "fetch_product", hent)
    v.scan()
    yield v
    with SessionLocal() as db:
        _ryd(db)


def _stale(d):
    return {a["slug"] for a in d["allergens"] if a["stale"]}


def test_familiens_egen_tekst_og_det_groenne_overlever_en_genhentning(vare):
    vare.bekraeft()
    d = vare.scan(senere=True)
    assert d["source"] == "off", "testen skal faktisk hente igen"
    assert d["result"] == "safe" and not _stale(d)
    assert d["product"]["ingredients_text"] == VORES


def test_ny_ordlyd_hos_off_tager_ikke_det_groenne(vare):
    vare.bekraeft()
    vare.scan(senere=True)
    vare.off("Majs, vand, salt, sukker, emulgator. Kan indeholde spor af allergener.")
    d = vare.scan(senere=True)
    assert d["result"] == "safe"
    assert EAN not in {v["ean"] for v in vare.c.get("/api/queue").json()
                       if v["mangler"] == "opskrift_aendret"}


@pytest.mark.parametrize("liste,tags,spor,resultat", [
    ("Majs, vand, skummetmælkspulver.", (), (), "unsafe"),
    ("Majs, vand. Kan indeholde spor af mælk.", (), (), "caution"),
    ("Majs, vand og smag.", ("en:milk",), (), "unsafe"),
    ("Majs, vand og smag.", (), ("en:milk",), "caution"),
])
def test_en_liste_der_naevner_allergenet_tager_det_groenne(vare, liste, tags, spor, resultat):
    vare.bekraeft()
    vare.off(liste, tags, spor)
    d = vare.scan(senere=True)
    assert d["result"] == resultat
    assert _stale(d) == {"maelkeprotein"}, "æg er stadig bekræftet"
    # Står det i listen, skal den ses. Et mærke alene står ikke i nogen tekst.
    assert d["product"]["ingredients_text"] == (VORES if tags or spor else liste)
    koe = {v["ean"]: v for v in vare.c.get("/api/queue").json()}
    assert koe[EAN]["mangler"] == "opskrift_aendret"


def test_samme_liste_siger_kun_til_een_gang(vare):
    vare.off("Majs, vand, skummetmælkspulver.")
    vare.scan(senere=True)
    vare.bekraeft()
    assert vare.scan(senere=True)["result"] == "safe", "listen var kendt ved bekræftelsen"
    vare.off("Majs, vand, sødmælkspulver.")
    assert vare.scan(senere=True)["result"] == "unsafe"
    vare.bekraeft()
    assert vare.scan(senere=True)["result"] == "safe", "afvist af et menneske, samme liste"


def test_advarslen_forsvinder_ikke_af_sig_selv(vare):
    """Nævner listen mælk, og gør den næste det ikke, er det stadig ikke
    motoren, der må give det grønne tilbage."""
    vare.bekraeft()
    vare.off("Majs, vand, skummetmælkspulver.")
    assert vare.scan(senere=True)["result"] == "unsafe"
    vare.off("Majs, vand, salt og peber.")
    d = vare.scan(senere=True)
    assert d["result"] == "unverified" and _stale(d) == {"maelkeprotein"}


def test_roed_dom_falder_ikke_til_graa_af_en_ny_liste(vare):
    vare.bekraeft(maelkeprotein="contains", aeg="free")
    vare.off("Majs, vand, salt og peber.")
    assert vare.scan(senere=True)["result"] == "unsafe"


def test_nyt_allergen_kraever_svar(vare):
    vare.bekraeft()
    d = vare.scan(allergener=A + ",soja")
    assert d["result"] == "unverified"
    assert not _stale(d)


def test_ubekraeftet_vare_faar_stadig_offs_nye_liste(vare):
    vare.off("Majs, vand, sukker.")
    assert vare.scan(senere=True)["product"]["ingredients_text"] == "Majs, vand, sukker."


def test_vare_ramt_foer_rettelsen_bliver_groen_igen(vare):
    """Rækker fra før 0.27.1: OFF's tekst har erstattet familiens, og
    off_liste er NULL."""
    vare.bekraeft()
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        p.ingredients_text, p.ingredients_hash = OFFS, ingredients_hash(OFFS)
        p.off_liste = None
        db.commit()
    assert vare.scan()["result"] == "safe"
    assert vare.scan(senere=True)["result"] == "safe"


def test_bekraeftet_uden_tekst_faar_offs_liste_naar_den_kommer(vare):
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        p.ingredients_text = p.ingredients_hash = p.off_liste = None
        db.commit()
    vare.bekraeft(tekst=None)
    d = vare.scan(senere=True)
    assert d["result"] == "safe"
    assert d["product"]["ingredients_text"] == OFFS


# --- hullerne, gennemgangen fandt i første udkast -----------------------

JB = "Majs, vand, jordbær, salt."


@pytest.mark.parametrize("raekkefoelge", ["efter", "foer"])
def test_nyt_allergen_ser_ogsaa_offs_liste(vare, raekkefoelge):
    """Familiens tekst nævner ikke jordbær, OFF's gør. Slås jordbær til, skal
    det siges — og vises — uanset om OFF's liste kom før eller efter."""
    if raekkefoelge == "foer":
        vare.off(JB)
        vare.scan(senere=True)
    vare.bekraeft()
    vare.off(JB)
    assert vare.scan(senere=True)["result"] == "safe", "jordbær er ikke valgt endnu"
    d = vare.scan(allergener=A + ",jordbaer")
    assert d["result"] == "unsafe"
    assert d["product"]["ingredients_text"] == JB
    h = next(a for a in d["allergens"] if a["slug"] == "jordbaer")["evidence"][0]
    assert d["product"]["ingredients_parsed"][h["start"]:h["end"]].startswith("jordbær")
    r = vare.c.get(f"/api/soeg?limit=200&allergens={A},jordbaer").json()["varer"]
    assert {v["ean"]: v["status"] for v in r}[EAN] == "unsafe"


def test_position_peger_aldrig_ind_i_den_forkerte_tekst(vare):
    vare.bekraeft("Majs og banan, vand", maelkeprotein="free", aeg="free")
    vare.off(JB)
    d = vare.scan(senere=True, allergener=A + ",jordbaer,banan")
    ev = {a["slug"]: a["evidence"] for a in d["allergens"]}
    assert d["product"]["ingredients_text"] == JB
    assert ev["banan"][0]["pattern"] and ev["banan"][0]["start"] is None
    assert ev["jordbaer"][0]["start"] is not None


@pytest.mark.parametrize("egen", [VORES, OFFS])
def test_nyt_maerke_uden_ny_tekst_tager_det_groenne(vare, egen):
    vare.bekraeft(egen)
    assert vare.scan(senere=True)["result"] == "safe"
    vare.off(OFFS, tags=["en:milk"])
    assert vare.scan(senere=True)["result"] == "unsafe"
    vare.bekraeft(egen)
    assert vare.scan(senere=True)["result"] == "safe", "set og afvist af et menneske"


def test_nyt_maerke_paa_en_vare_uden_liste_hos_off(vare):
    vare.bekraeft()
    vare.off(None, tags=["en:milk"])
    assert vare.scan(senere=True)["result"] == "unsafe"


@pytest.mark.parametrize("naeste", [
    ("Majs, vand, lupinmel.", ()), ("Majs, vand og smag.", ()), (None, ()),
])
def test_modsagt_bliver_staaende_til_et_menneske_svarer(vare, naeste):
    vare.bekraeft(maelkeprotein="free", aeg="free", lupin="free")
    vare.off("Majs, vand og smag.", tags=["en:milk"])
    assert vare.scan(senere=True)["result"] == "unsafe"
    vare.off(*naeste)
    d = vare.scan(senere=True)
    assert d["result"] != "safe" and "maelkeprotein" in _stale(d)
    vare.bekraeft()
    assert vare.scan(senere=True)["result"] == "safe"


def test_fravalgt_allergen_sletter_ikke_familiens_tekst(vare):
    vare.bekraeft(maelkeprotein="free", aeg="free", lupin="free")
    vare.off("Majs, vand, lupinmel.")
    d = vare.scan(senere=True)
    assert d["result"] == "safe"
    assert d["product"]["ingredients_text"] == VORES
    assert vare.scan(allergener=A + ",lupin")["result"] == "unsafe"


def test_gammel_modsagt_raekke_bliver_ikke_groen_af_opdateringen(vare):
    """Før 0.27.1: OFF's liste nævner mælk og har erstattet teksten. Hverken
    opdateringen eller en senere, uskyldig liste må give det grønne tilbage."""
    vare.bekraeft()
    slem = "Majs, vand, skummetmælkspulver."
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        p.ingredients_text, p.ingredients_hash, p.off_liste = slem, ingredients_hash(slem), None
        for v in db.scalars(select(Verdict).where(Verdict.product_ean == EAN)):
            v.modsagt = None
        db.commit()
    assert vare.scan()["result"] == "unsafe"
    vare.off("Majs, vand, salt og peber.")
    d = vare.scan(senere=True)
    assert d["result"] != "safe" and _stale(d) == {"maelkeprotein"}


def test_svar_paa_en_modsigelse_sletter_ikke_familiens_tekst(vare):
    """Dialogen er forudfyldt med OFF's liste, når det er den, der modsiger."""
    slem = "Majs, vand, skummetmælkspulver."
    vare.bekraeft("Majs og banan, vand", maelkeprotein="free", aeg="free")
    vare.off(slem)
    d = vare.scan(senere=True)
    assert d["product"]["ingredients_text"] == slem
    vare.bekraeft(slem, aftryk=d["product"]["aftryk"], maelkeprotein="free", aeg="free")
    assert vare.scan(senere=True)["result"] == "safe"
    assert vare.scan(allergener=A + ",banan")["result"] == "unsafe", "banan stod på pakken"


def test_man_kan_ikke_afvise_noget_man_ikke_har_set(vare):
    """Telefon A har varen åben; B's opslag henter en liste med mælk; A gemmer."""
    vare.bekraeft()
    a = vare.scan()["product"]["aftryk"]
    vare.off("Majs, vand, skummetmælkspulver.")
    b = vare.scan(senere=True)["product"]["aftryk"]
    assert a != b
    vare.bekraeft(aftryk=a)
    d = vare.scan()
    assert d["result"] == "unsafe" and _stale(d) == {"maelkeprotein"}
    vare.bekraeft(aftryk=b)
    assert vare.scan(senere=True)["result"] == "safe"


def test_gammelt_kort_kan_ikke_rydde_en_advarsel_der_kom_og_gik(vare):
    vare.bekraeft()
    a = vare.scan()["product"]["aftryk"]
    vare.off("Majs, vand, skummetmælkspulver.")
    vare.scan(senere=True)
    vare.off("Majs, vand, salt og peber.")
    vare.scan(senere=True)
    vare.bekraeft(aftryk=a)
    assert _stale(vare.scan()) == {"maelkeprotein"}


def test_maerke_hentet_foer_opdateringen_bliver_sagt_een_gang(vare):
    vare.bekraeft()
    with SessionLocal() as db:
        db.get(Product, EAN).off_allergen_tags = ["en:milk"]
        for v in db.scalars(select(Verdict).where(Verdict.product_ean == EAN)):
            v.modsagt = None
        db.commit()
    vare.off(OFFS, tags=["en:milk"])
    assert vare.scan(senere=True)["result"] == "unsafe"
    vare.bekraeft()
    assert vare.scan(senere=True)["result"] == "safe"
    vare.off("Majs, vand og salt i lage.", tags=["en:milk"])
    assert vare.scan(senere=True)["result"] == "safe", "afvist mærke, kun ny ordlyd"
    vare.off("Majs, vand, sødmælkspulver.", tags=["en:milk"])
    assert vare.scan(senere=True)["result"] == "unsafe", "nu står det også i listen"


@pytest.mark.parametrize("liste", [
    "Majs, vand, yoghurtkultur.",
    # En unavngiven sporsætning må ikke skjule, at ordet også står der.
    "Majs, vand, yoghurtkultur. Kan indeholde spor af andre ting.",
    "Majs, vegansk mayonnaise (rapsolie).",
])
def test_et_ord_der_skal_ses_efter_goer_det_groenne_gult(vare, liste):
    """0.34.0: »gul, så et menneske ser efter« gælder også en vare, der ER
    bekræftet. »Emulgator« og de andre vage ord rører den stadig ikke."""
    vare.bekraeft()
    vare.off("Majs, vand og salt, emulgator, naturligt aroma.")
    assert vare.scan(senere=True)["result"] == "safe"
    vare.off(liste)
    assert vare.scan(senere=True)["result"] == "caution"
    r = vare.c.get(f"/api/soeg?limit=200&allergens={A}").json()["varer"]
    assert [v["status"] for v in r if v["ean"] == EAN] == ["caution"]
    # Mennesket har set efter: så er den grøn, også ved næste opslag.
    vare.bekraeft(liste)
    assert vare.scan(senere=True)["result"] == "safe"


def test_filtret_kender_begge_lister_ogsaa_efter_bekraeft_og_reindex(vare):
    from app.cli import reindex

    def skjult():
        r = vare.c.get("/api/products?exclude=jordbær&limit=500").json()
        return EAN not in str(r)

    vare.bekraeft()
    vare.off(JB)
    vare.scan(senere=True)
    assert skjult()
    vare.bekraeft("Majs, vand og salt")
    assert skjult(), "efter en bekræftelse"
    reindex()
    assert skjult(), "efter reindex"
