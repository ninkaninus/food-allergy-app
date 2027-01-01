"""Avocado, abrikos, hindbær, fersken og farvestofferne E100–E199 (0.42.0)."""
import pathlib

import pytest

from app.matcher import Ruleset, State

R = Ruleset(pathlib.Path(__file__).resolve().parents[1] / "data" / "allergens.yaml")
ROED, GUL, INTET = State.CONTAINS, State.TRACE_RISK, State.UNKNOWN


def dom(slug, tekst, **kw):
    return R.evaluate(slug, tekst, **kw).state


@pytest.mark.parametrize("slug, tekst, ventet", [
    ("avocado", "Avokadoolie, salt", ROED), ("avocado", "Guacamole (62 %)", ROED),
    ("abrikos", "Sukker, abrikoskerner", ROED), ("abrikos", "Aprikosmarmelad", ROED),
    ("abrikos", "Persipan", GUL), ("abrikos", "Tørret frugt", GUL),
    ("hindbaer", "Hindbærpuré (31 %)", ROED), ("hindbaer", "HINDBAER", ROED), ("hindbaer", "Hallon", ROED),
    ("hindbaer", "Røde bær", GUL), ("hindbaer", "Hindbæraroma", GUL),
    ("brombaer", "Brombærpuré (12 %)", ROED), ("brombaer", "BROMBAER", ROED), ("brombaer", "Björnbär", ROED), ("brombaer", "Bjørnebær", ROED),
    ("brombaer", "Brombeeren", ROED), ("brombaer", "Blackberries", ROED), ("brombaer", "Skovbær", GUL), ("brombaer", "Brombæraroma", GUL),
    ("brombaer", "Boysenbær", ROED), ("hindbaer", "Boysenbær", ROED), ("brombaer", "Tayberries", ROED), ("hindbaer", "Tayberries", ROED), ("brombaer", "Morbær", INTET), ("brombaer", "Hindbær, jordbær, blåbær, solbær", INTET),
    ("hindbaer", "Brombær", INTET), ("jordbaer", "Brombær", INTET),
    ("kiwi", "Kiwipuré (8 %)", ROED), ("kiwi", "KIWIFRUGT", ROED), ("kiwi", "Kiwifruit", ROED), ("kiwi", "Kiiviä", ROED), ("kiwi", "Grøn kiwi, æble", ROED),
    ("kiwi", "Tropisk frugt", GUL), ("kiwi", "Kiwiaroma", GUL), ("kiwi", "Multifrugtsaft", GUL), ("kiwi", "Æble, banan, mango", INTET), ("kiwi", "Produceret for KIWI Norge AS", INTET),
    ("kiwi", "Produceret for KIWI Norge AS. Æble, kiwi", ROED),
    ("fersken", "Fersken (6 %)", ROED), ("fersken", "Ferskner i juice", ROED), ("fersken", "Persikor", ROED),
    ("noedder", "Mandlar", ROED), ("noedder", "Skalfrugter", ROED), ("noedder", "Krokant", GUL), ("jordnoed", "Peanøtter", ROED),
    ("hindbaer", "Vilde bær", GUL), ("jordbaer", "Forest fruits", GUL), ("fersken", "Nektarinpuré", ROED), ("fersken", "Persika", ROED),
    ("fersken", "Ferske æg", INTET), ("fersken", "Frugtblanding", GUL),
    ("noedder", "Cashewnødder", ROED), ("noedder", "Hasselnötter", ROED), ("noedder", "Nøtter", ROED),
    ("noedder", "Pinjekerner", GUL), ("noedder", "Nötkött", INTET), ("noedder", "Kokosnötter, jordnøtter", INTET),
    ("jordnoed", "Jordnötter", ROED), ("jordnoed", "Erdnüsse", ROED),
])
def test_ordene(slug, tekst, ventet):
    assert dom(slug, tekst) == ventet
    assert dom(slug, tekst, ocr=True) == ventet, "også læst af et billede"


@pytest.mark.parametrize("tekst", [
    "farvestof (E100)", "farvestof E199", "Farvestof: E 160a", "E-102", "e150d", "E150 d", "E131 V", "(E104,E110)", "E129.",
    "tartrazin", "farvestof (karotener)", "carmine", "karamelkulør", "Farvestof (E120), 100 g", "E-nr. 102", "E nr. 120", "betacaroten", "kulør",
    "uden kunstige farvestoffer, men med E102",
])
def test_farvestoffer_er_roede_ved_nummer_og_navn(tekst):
    assert dom("farvestof", tekst) == ROED
    assert dom("farvestof", tekst, ocr=True) == ROED


@pytest.mark.parametrize("tekst", [
    "E1422", "stivelse (E1105)", "E200", "E99", "E330", "E 1420", "e 150 g", "e150g", "℮ 150 g", "e 100 ml", "100 g e 120 stk",
    "uden kunstige farvestoffer", "uden kunstige farve- og aromastoffer", "ingen tilsatte farvestoffer", "amarantmel", "grøn salat",
    "farvende koncentrat (gulerod)", "SE100", "ello elos",
])
def test_det_der_ligner_et_farvestof_er_det_ikke(tekst):
    assert dom("farvestof", tekst) == INTET
    assert dom("farvestof", tekst, ocr=True) == INTET


@pytest.mark.parametrize("tekst", ["farvestof", "Farve: rød", "farve (ukendt)", "farvestof (riboflavin)", "calciumcarbonat", "kunstigt farvestof"])
def test_uden_nummer_eller_med_to_formaal_skal_et_menneske_se_efter(tekst):
    assert dom("farvestof", tekst) == GUL


@pytest.mark.parametrize("tekst", ["farvestof (E1O2)", "farvestof (EI02)", "El60a", "E12O"])
def test_et_nummer_med_et_fejllaest_ciffer(tekst):
    assert dom("farvestof", tekst, ocr=True) == ROED


def test_hvert_nummer_fra_100_til_199_og_ingen_andre():
    assert [n for n in range(1, 2000) if dom("farvestof", f"vand, E{n}, salt") == ROED] == list(range(100, 200))


def test_spor_i_orden_skjuler_kun_sporet():
    t = "Sukker. Kan indeholde spor af æg."
    assert dom("aeg", t) == GUL and dom("aeg", t, spor=False) == INTET
    assert dom("aeg", "Æg, sukker. Kan indeholde spor af æg.", spor=False) == ROED
    assert dom("aeg", "Emulgator. Kan indeholde spor af æg.", spor=False) == GUL, "det usikre stod bag sporet"
    assert dom("jordnoed", "Kan indeholde spor af æg Ingredienser: peanuts", spor=False) == ROED
    assert dom("aeg", "Sukker", off_trace_tags=["en:eggs"]) == GUL
    assert dom("aeg", "Sukker", off_trace_tags=["en:eggs"], spor=False) == INTET
    assert R.naevner_spor("aeg", t) and not R.naevner_spor("banan", t) and not R.naevner_spor("aeg", "Æg, sukker")


@pytest.mark.parametrize("tekst", [
    "Hvedemel, olie (kan indeholde spor af soja), smør, salt", "Kan indeholde spor af mælk Hvedemel, smør, sukker",
    "Kan indeholde spor af mælk\nHvedemel, skummetmælkspulver", "Kan indeholde spor af nødder lngredlenser: havre, smør",
    "Kan indeholde spor af nødder: hvedemel, smør, æg.", "Kan indeholde spor af nødder+smør+hvede", "Kan indeholde spor af nødder-smør-hvede", "Kan indeholde spor af nødder–smør–hvede",
    "olie {kan indeholde spor af soja}, smør", "(kan indeholde spor af soja) (kan indeholde spor af æg), smør",
])
def test_spor_i_orden_skjuler_ikke_en_liste_der_fortsaetter(tekst):
    assert dom("maelkeprotein", tekst, spor=False) != INTET
    assert dom("maelkeprotein", tekst, spor=False, ocr=True) != INTET


@pytest.mark.parametrize("tekst", [
    "Sukker. Kan indeholde spor af mælk, æg og nødder.", "Sukker (kan indeholde spor af mælk)", "Sukker. Kan indeholde spor af andre nødder samt mælk",
])
def test_en_ren_sporsaetning_er_i_orden(tekst):
    assert dom("maelkeprotein", tekst, spor=False) == INTET


@pytest.mark.parametrize("tekst", ["Kuller (60 %)", "plantekerner", "plantekost"])
def test_harmloese_ord_er_ikke_en_farve_paa_et_billede(tekst):
    assert dom("farvestof", tekst, ocr=True) == INTET
    assert dom("fisk", "Kuller (60 %)", ocr=True) == ROED


@pytest.mark.parametrize("ord_", ["kulør", "kuler", "kuiør", "ku1ør"])
def test_et_fejllaest_kuloer_bliver_stadig_fundet(ord_):
    assert dom("farvestof", f"Vand, {ord_}, salt", ocr=True) == ROED
