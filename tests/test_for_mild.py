"""Tekster, appen sagde »fandt ingenting« eller kun »spor« om, selv om det står der. Fundet 1. januar 2027."""
import pathlib

import pytest

from app.matcher import Basis, Ruleset, State, normalize

R = Ruleset(pathlib.Path(__file__).resolve().parents[1] / "data" / "allergens.yaml")
BEGGE = pytest.mark.parametrize("ocr", [False, True])


@BEGGE
@pytest.mark.parametrize("slug,tekst,ventet", [
    # E-numre skrives tit med mellemrum eller streg på danske pakker
    ("sulfit", "Abrikoser, konserveringsmiddel (E 220)", State.CONTAINS),
    ("sulfit", "Kartofler, E-223", State.CONTAINS),
    ("aeg", "Ost, konserveringsmiddel: E 1105", State.CONTAINS),
    ("soja", "Sukker, emulgator (E 322)", State.TRACE_RISK),
    # danske ord med allergenet bagest
    ("maelkeprotein", "Kylling, cremefraiche 18 %, salt", State.CONTAINS),
    ("maelkeprotein", "Crème fraiche, salt", State.CONTAINS),
    ("maelkeprotein", "Kaffefløde 9 %", State.CONTAINS),
    ("maelkeprotein", "Hvidost, salt", State.CONTAINS),
    ("maelkeprotein", "Glukosesirup, laktose, salt", State.TRACE_RISK),
    # nabosprogene
    ("gluten", "Vetemjöl, vatten, salt", State.CONTAINS),
    ("gluten", "Hvetemel, vann, salt", State.CONTAINS),
    ("gluten", "Weizenmehl, Wasser, Salz", State.CONTAINS),
    ("gluten", "Haferflocken, Zucker", State.CONTAINS),
    ("sennep", "Vatten, senapsfrö", State.CONTAINS),
    ("sennep", "Wasser, Senfkörner", State.CONTAINS),
    ("fisk", "Lachs, Salz", State.CONTAINS),
    ("krebsdyr", "Räkor, salt", State.CONTAINS),
    ("bloeddyr", "Miesmuscheln, Salz", State.CONTAINS),
    # listen fortsætter efter sporet
    ("maelkeprotein", "Sukker, kakaosmør (kan indeholde spor af nødder), smør, salt", State.CONTAINS),
    ("maelkeprotein", "Kan indeholde spor af nødder\nIndeholder mælk", State.CONTAINS),
    ("noedder", "Sukker, kakaosmør (kan indeholde spor af nødder), smør, salt", State.TRACE_RISK),
    ("maelkeprotein", "Sukker, mæl\u00adkepulver", State.CONTAINS),
])
def test_det_staar_der(slug, tekst, ventet, ocr):
    assert R.evaluate(slug, tekst, ocr=ocr).state == ventet


@BEGGE
@pytest.mark.parametrize("slug,tekst", [
    ("aeg", "Kartofler. Oprindelse: Ægypten"), ("fisk", "Olivenolie fra Tunesien"), ("sulfit", "Kartofler, netto e 220 g"),
    ("fisk", "Sødestof: sorbitol. Overdreven indtagelse kan virke lakserende"), ("maelkeprotein", "Laktosefri, uden laktose"),
    ("fisk", "Cola: vand, sukker, farve (sukkerkulør)"), ("sulfit", "Ris, natriumsulfat"), ("gluten", "Kontrolleret af veterinær"), ("sennep", "Kan give senfølger"),
])
def test_og_det_her_goer_ikke(slug, tekst, ocr):
    assert R.evaluate(slug, tekst, ocr=ocr).state == State.UNKNOWN


@BEGGE
@pytest.mark.parametrize("tekst", ["Farine de blé, sucre, beurre, œufs, lait", "Farina di frumento, zucchero, burro, uova", "Mąka pszenna, cukier, masło"])
def test_et_sprog_reglerne_ikke_kender_er_ikke_tjekket(tekst, ocr):
    assert R.evaluate("sesam", tekst, ocr=ocr).basis == Basis.FREMMED_SPROG
    assert R.evaluate("sesam", tekst + ". Hvedemel, sukker", ocr=ocr).basis == Basis.NOT_FOUND_IN_TEXT


def test_usynlige_tegn_deler_ikke_et_ord():
    assert normalize("Mæl\u00adke\u2060pulver") == "mælkepulver"
    assert normalize("Salt\u200bmælk") == "salt mælk", "et usynligt mellemrum er et mellemrum"


def test_e_nummer_foer_et_l_er_ikke_liter():
    for t in ("Emulgator E322 L", "Emulgator E322", "Emulgator E 322", "Emulgator E-322"):
        assert R.evaluate("soja", t).state == State.TRACE_RISK, t
