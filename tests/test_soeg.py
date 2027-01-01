"""
Butiks-søgningen (/api/soeg) deler domslogik med scan-skærmen, og det
vigtigste her er det, den IKKE må: vise en vare som sikker, når den
manuelle dom er forældet, eller når motoren ville advare.

(0.25.0 fjernede den gamle godkendt-liste fra regnearket — se
_drop_imported_product_tabellen() i app/db.py. Søgningen er nu en flad
liste over de scannede varer alene.)
"""
import os
import pathlib
import sys
import tempfile

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault(
    "RULES_PATH",
    str(pathlib.Path(__file__).resolve().parents[1] / "data" / "allergens.yaml"),
)
os.environ.setdefault("COOKIE_SECURE", "0")

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import SessionLocal, default_household, init_db
from app.main import app
from app.matcher import ingredients_hash
from app.models import Allergen, Product, Verdict


@pytest.fixture(scope="module")
def client():
    init_db()
    with SessionLocal() as db:
        hh = default_household(db)
        maelk = db.scalar(select(Allergen).where(Allergen.slug == "maelkeprotein"))

        def vare(ean, navn, tekst):
            db.add(Product(ean=ean, name=navn, brand="Testbageren",
                           ingredients_text=tekst, ingredients_hash=ingredients_hash(tekst)))
            return tekst

        vare("5799990000001", "Testbrød Hvid", "Hvedemel, mælk, gær, salt")
        vare("5799990000002", "Testbrød Rug", "Rugmel, vand, surdej, salt")
        t3 = vare("5799990000003", "Testbrød Grøn", "Rugmel, vand, salt")
        t4 = vare("5799990000004", "Testbrød Gammel", "Rugmel, vand, skummetmælkspulver")
        vare("5799990000006", "Listepålæg Skinke", "Svinekød, salt, krydderier")

        # Grøn: manuel FREE-dom med MATCHENDE hash -> ægte 'safe'
        db.add(Verdict(household_id=hh.id, product_ean="5799990000003",
                       allergen_id=maelk.id, state="free", basis="manual",
                       ingredients_hash=ingredients_hash(t3)))
        # Gammel: manuel FREE-dom, men listen er en anden nu og NÆVNER mælk
        db.add(Verdict(household_id=hh.id, product_ean="5799990000004",
                       allergen_id=maelk.id, state="free", basis="manual",
                       ingredients_hash="00000000000000000000000000000000"))
        db.commit()
    return TestClient(app)


def _hent(client, **params):
    r = client.get("/api/soeg", params={"allergens": "maelkeprotein", **params})
    assert r.status_code == 200
    return r.json()["varer"]


def test_soegning_paa_navn_rammer_alle_broed(client):
    navne = {p["navn"] for p in _hent(client, q="testbrød")}
    assert navne == {"Testbrød Hvid", "Testbrød Rug", "Testbrød Grøn", "Testbrød Gammel"}


def test_kun_sikre_viser_kun_manuelt_bekraeftede(client):
    hits = _hent(client, q="testbrød", status="safe")
    assert [p["navn"] for p in hits] == ["Testbrød Grøn"]


def test_ikke_tilladt_viser_varen_med_allergenet(client):
    hits = _hent(client, q="testbrød", status="unsafe")
    assert [p["navn"] for p in hits] == ["Testbrød Gammel", "Testbrød Hvid"]
    assert all("Mælkeprotein" in p["problemer"] for p in hits)


def test_foraeldet_dom_er_ALDRIG_sikker(client):
    """Listen kom til at nævne mælk efter godkendelsen — varen må ikke stå
    som sikker, uanset at der findes en manuel FREE-dom. Samme regel som
    scan-skærmen, og den vigtigste egenskab ved hele listen."""
    sikre = {p["navn"] for p in _hent(client, q="testbrød", status="safe")}
    assert "Testbrød Gammel" not in sikre
    roede = {p["navn"]: p for p in _hent(client, q="testbrød", status="unsafe")}
    assert roede["Testbrød Gammel"]["stale"] is True


def test_uafklaret_samler_resten(client):
    navne = {p["navn"] for p in _hent(client, q="testbrød", status="uafklaret")}
    assert navne == {"Testbrød Rug"}


def test_tom_soegning_og_ugyldig_status(client):
    assert _hent(client, q="findesikke-xyzzy") == []
    r = client.get("/api/soeg", params={"status": "grøn"})
    assert r.status_code == 400
    # "uscannet" var en gyldig status, dengang arket fandtes — nu findes
    # der ingen uscannede rækker, og værdien er ikke længere gyldig.
    r = client.get("/api/soeg", params={"status": "uscannet"})
    assert r.status_code == 400


def test_facetter_taeller_status_uden_arket(client):
    r = client.get("/api/soeg", params={"allergens": "maelkeprotein", "q": "testbrød"})
    f = r.json()["facetter"]
    assert set(f.keys()) == {"status", "gruppe", "butik"}
    assert f["status"]["alle"] == 4
    assert f["status"]["safe"] == 1
    assert f["status"]["unsafe"] == 2
    assert f["status"]["uafklaret"] == 1
    assert "kategori" not in f
    assert "grupper" not in r.json()


def test_fri_for_skjuler_varer_hvor_allergenet_er_fundet(client):
    """Men det er IKKE et løfte om at resten er fri — de ukendte bliver
    stående med deres egen farve, og det er hele pointen."""
    uden = {p["navn"] for p in _hent(client, q="testbrød", fri_for="maelkeprotein")}
    assert "Testbrød Hvid" not in uden          # mælk fundet -> væk
    assert "Testbrød Rug" in uden               # ukendt -> stadig med
    assert all(p["status"] != "safe" or p["navn"] == "Testbrød Grøn"
               for p in _hent(client, q="testbrød", fri_for="maelkeprotein"))


def test_soegning_folder_aeoeaa(client):
    """'palaeg' skal finde 'Listepålæg' — ellers skal man ramme æ/ø/å
    præcist på et telefontastatur i en butik."""
    assert {p["navn"] for p in _hent(client, q="palaeg")} == {"Listepålæg Skinke"}


def test_svaret_er_en_flad_liste_uden_arkfelter(client):
    """0.25.0: ingen grupper/hylder, ingen kategori, ingen liste_id/
    paa_listen — det gamle regneark er væk, og hver vare har en EAN."""
    v = _hent(client, q="testbrød")[0]
    assert set(v.keys()) == {"ean", "navn", "butikker", "loes", "gruppe", "maerke", "billede", "mini_url", "status",
                              "stale", "uenig", "problemer", "spor", "liste", "gentjek"}
    assert v["ean"]


def test_svaret_er_sorteret_det_gode_foerst(client):
    navne = [p["navn"] for p in _hent(client, q="testbrød")]
    # safe (Grøn) foran de uafklarede (Rug, Gammel), unsafe (Hvid) sidst
    assert navne.index("Testbrød Grøn") < navne.index("Testbrød Rug")
    assert navne.index("Testbrød Rug") < navne.index("Testbrød Hvid")
    assert navne[-1] == "Testbrød Hvid"


def test_kobling_ruten_findes_ikke_laengere(client):
    """POST /api/liste/{id}/stregkode hørte til arket — den er fjernet
    sammen med resten af mekanismen, ikke kun rækkerne."""
    r = client.post("/api/liste/1/stregkode", json={"ean": "5799990000001"})
    assert r.status_code == 404


def test_product_visningsnavn_foelger_navn_manuelt():
    """
    Reglen bor på modellen (Product.visningsnavn), ikke kun i
    _visningsnavn() i app/main.py — se test_filter_products_bruger_
    visningsnavn herunder for hvorfor det er sat der, ikke kun i en
    hjælpefunktion, der kan glemmes ét sted mens den huskes et andet.
    """
    from app.models import Product as P
    p = P(ean="0", name="Open Food Facts' gæt")
    assert p.visningsnavn == "Open Food Facts' gæt"
    p.navn_manuelt = "Familiens eget navn"
    assert p.visningsnavn == "Familiens eget navn", "navn_manuelt vandt ikke i visningsnavn"


def test_filter_products_bruger_visningsnavn(client):
    """
    `filter_products()` (app/ingredients.py, bruges af /api/products, som
    »Fri for«-fanen kalder) returnerede før `p.name` rå — en vare, familien
    selv har navngivet (product.navn_manuelt), stod dér som »Uden navn«,
    selvom scan-skærmen og /api/soeg viste navnet fint.
    """
    from app import ingredients as ix

    ean = "5799990000099"
    with SessionLocal() as db:
        db.add(Product(ean=ean, name=None, navn_manuelt="Familiens Eget Navn",
                       ingredients_text="Vand, ualmindeligtsjaeldeningrediens99"))
        db.flush()
        ix.index_product(db, ean, None, [], "Vand, ualmindeligtsjaeldeningrediens99")
        db.commit()
        rows = ix.filter_products(db, include=["ualmindeligtsjaeldeningrediens99"], limit=50)
    assert len(rows) == 1, "testens egen ingrediens matchede uventet flere varer"
    assert rows[0]["ean"] == ean
    assert rows[0]["name"] == "Familiens Eget Navn", (
        "filter_products() viser stadig p.name rå i stedet for p.visningsnavn"
    )


# --- »hvilket smør må jeg købe?« (0.34.0) -----------------------------------

@pytest.mark.parametrize("q,navn,maerke,traef", [
    ("smør", "Stege- Og Bagemargarine", "Lise", 1),
    ("smor", "Stege- Og Bagemargarine", "Lise", 1),
    ("SMØR", "Plantesmør", None, 2),
    ("smør lise", "Stege- Og Bagemargarine", "Lise", 1),
    ("lise margarine", "Stege- Og Bagemargarine", "Lise", 2),
    ("smør kohberg", "Stege- Og Bagemargarine", "Lise", 0),
    ("brød", "Surdejs baguettes med rug", "Bakerfield", 1),
    ("brød", "Rugbrøds boller", "Kohberg", 2),
    ("pasta", "Penne", "REMA 1000", 1),
    ("havredrik", "Økologisk Havre Drik", "Naturli'", 2),
    ("havre-drik", "Havredrik", None, 2),
    ("havremælk", "Økologisk Havre Drik", "Naturli'", 1),
    ("havremælk", "Havregryn - Finvalsede", "REMA 1000", 0),
    ("kokosmælk", "Coconut milk", "REMA 1000", 1),
    ("smør", "Solsikkemargarine", None, 1),
    ("is", "Digestive", "Karen Volf", 0),
    ("is", "Jordbær is", None, 2),
    ("ris", "Langkornede Jasminris", None, 2),
    ("smør", "Salted Potato Chips", "Snaxters", 0),
    ("%_", "Penne", None, 0),
])
def test_navnetraef(q, navn, maerke, traef):
    from app.main import _navnetraef
    assert _navnetraef(q, navn, maerke) == traef


@pytest.fixture(scope="module")
def smoer(client):
    """Fire slags »smør« og en sikker vare uden navn."""
    from app.models import ProductPhoto
    with SessionLocal() as db:
        hh = default_household(db)
        maelk = db.scalar(select(Allergen).where(Allergen.slug == "maelkeprotein"))

        def vare(ean, navn, tekst, fri, svaret_paa=None):
            h = ingredients_hash(tekst)
            db.add(Product(ean=ean, name=navn, ingredients_text=tekst, ingredients_hash=h))
            if fri:
                db.add(Verdict(household_id=hh.id, product_ean=ean, allergen_id=maelk.id,
                               state="free", basis="manual",
                               ingredients_hash=ingredients_hash(svaret_paa) if svaret_paa else h))

        vare("5799990000101", "Zebramargarine", "Rapsolie, vand", True)
        vare("5799990000102", "Zebra plantesmør", "Rapsolie, vand", True)
        vare("5799990000103", "Zebra smørbar", "Rapsolie, vand", False)
        vare("5799990000104", "Zebra smør", "Fløde, salt", False)
        vare("5799990000105", None, "Rapsolie, vand", True)
        vare("5799990000106", None, "Fløde, salt", False)
        vare("5799990000107", None, "Rapsolie, vand", False)
        # Svaret »fri«, men listen nævner mælk nu: ikke sikker, og ikke talt med.
        vare("5799990000109", None, "Rapsolie, skummetmælk", True, svaret_paa="Rapsolie")
        vare("5799990000108", "Zebra yoghurt af havre", "Havre, vand, jordbær 10 %", True)
        for nr, slags in enumerate(("front", "front", "deklaration")):
            db.add(ProductPhoto(household_id=hh.id, product_ean="5799990000101", slags=slags,
                                fil=f"zebra{nr}.jpg"))
        db.commit()
        nyeste = max(db.scalars(select(ProductPhoto.id).where(
            ProductPhoto.product_ean == "5799990000101", ProductPhoto.slags == "front")))
    return client, nyeste


def test_smoer_finder_den_margarine_familien_har_bekraeftet(smoer):
    client, nyeste = smoer
    d = client.get("/api/soeg", params={"allergens": "maelkeprotein", "q": "zebra smør",
                                        "status": "safe"}).json()
    # Zebra plantesmør hedder selv smør, så den står først.
    assert [v["navn"] for v in d["varer"]] == ["Zebra plantesmør", "Zebramargarine"]
    assert {v["status"] for v in d["varer"]} == {"safe"}
    assert d["facetter"]["status"] == {"alle": 4, "safe": 2, "unsafe": 1, "uafklaret": 1}
    assert d["varer"][1]["mini_url"].endswith(f"/foto/front/{nyeste}?mini=1")
    assert d["varer"][0]["mini_url"] is None


def test_sikker_gaelder_kun_det_der_er_valgt(smoer):
    """Bekræftet fri for mælk siger intet om jordbær."""
    d = smoer[0].get("/api/soeg", params={"allergens": "maelkeprotein,jordbaer",
                                          "q": "zebra smør", "status": "safe"}).json()
    assert d["varer"] == [] and d["facetter"]["status"]["safe"] == 0


def test_sikre_varer_uden_navn_taelles_og_kan_vises(smoer):
    p = {"allergens": "maelkeprotein", "status": "safe"}
    d = smoer[0].get("/api/soeg", params={**p, "q": "zebra"}).json()
    antal = d["sikre_uden_navn"]
    assert "5799990000105" not in {v["ean"] for v in d["varer"]}
    d = smoer[0].get("/api/soeg", params={**p, "uden_navn": "1"}).json()
    # Andre testfiler deler databasen, når hele suiten kører samlet, så her ses kun
    # på de fire herfra: kun den ene er sikker. Tallet er dem, der så vises.
    her = {f"57999900001{n:02}" for n in (5, 6, 7, 9)}
    assert {v["ean"] for v in d["varer"]} & her == {"5799990000105"}
    assert antal == len(d["varer"])
    assert {v["navn"] for v in d["varer"]} == {"Uden navn"}


def test_skjul_virker_ogsaa_for_et_allergen_familien_ikke_tjekker_for(smoer):
    """Varen er sikker for mælk og har jordbær i. »Skjul jordbær« skal skjule den."""
    p = {"allergens": "maelkeprotein", "q": "zebra yoghurt", "status": "safe"}
    def navne(**mere):
        return [v["navn"] for v in smoer[0].get("/api/soeg", params={**p, **mere}).json()["varer"]]
    assert navne() == ["Zebra yoghurt af havre"], "dommen er uændret af det, der ikke tjekkes for"
    assert navne(fri_for="banan") == ["Zebra yoghurt af havre"]
    assert navne(fri_for="jordbaer") == []


def test_et_soegeord_rammer_ikke_sin_egen_noegle():
    """Værdier, der allerede indeholder nøglen, gør ingen forskel. De må gerne
    stå der, men en TOM værdi ville ramme alt."""
    from app.main import _OGSAA
    assert _OGSAA and all(len(a) >= 2 for v in _OGSAA.values() for a in v)


@pytest.fixture(scope="module")
def skjul(client):
    """Tre varer til »Skjul varer med«: med palmeolie, uden, og en uden liste."""
    from app import ingredients as ix
    with SessionLocal() as db:
        for ean, navn, tekst in (("5799990000301", "Kvistkiks Palme", "Hvedemel, PALMEOLIE, 100% salt"),
                                 ("5799990000302", "Kvistkiks Ren", "Hvedemel, rapsolie"),
                                 ("5799990000303", "Kvistkiks Ukendt", None),
                                 ("5799990000304", "Kvistkiks Off", "se pakken")):
            db.add(Product(ean=ean, name=navn, ingredients_text=tekst, ingredients_hash=ingredients_hash(tekst)))
            db.flush()
            # Den sidste kender kun ordet fra Open Food Facts' egne led.
            ix.index_product(db, ean, [{"id": "en:palm-oil", "text": "palmeolie"}] if navn.endswith("Off") else None, [], tekst)
        db.commit()
    return lambda **p: client.get("/api/soeg", params={"q": "kvistkiks", "allergens": "maelkeprotein", **p}).json()


def test_uden_et_ord_skjuler_i_den_samme_liste(skjul):
    """Teksten, indekset og navnet tæller. Den uden liste bliver stående og siger det selv."""
    foer = {v["ean"]: v["status"] for v in skjul()["varer"]}
    assert len(foer) == 4
    d = skjul(uden="palmeolie")
    assert {v["navn"]: v["liste"] for v in d["varer"]} == {"Kvistkiks Ren": True, "Kvistkiks Ukendt": False}
    assert d["facetter"]["status"]["alle"] == d["antal"] == 2
    assert all(foer[v["ean"]] == v["status"] for v in d["varer"]), "et fravalg må aldrig ændre en farve"
    assert "Kvistkiks Ukendt" not in {v["navn"] for v in skjul(uden="ukendt")["varer"]}


def test_uden_er_ord_og_ikke_et_moenster(skjul):
    """`%` ramte alt i databasen, og et enkelt bogstav skjulte næsten alt."""
    assert skjul(uden="%%")["antal"] == skjul(uden="a")["antal"] == skjul(uden=" , ,")["antal"] == 4
    assert skjul(uden="a*")["antal"] == 4 and skjul(uden="palme\x00olie")["antal"] == 2, "et NUL gav 500 på Postgres"
    assert skjul(uden="rapsolie, PalmeOlie")["antal"] == 1
    assert skjul(uden=",".join(["findesikke"] * 10 + ["palmeolie"]))["antal"] == 4, "højst ti ord"
