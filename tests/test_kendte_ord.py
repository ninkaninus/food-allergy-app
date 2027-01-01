"""
Falsk mælk på familiens egne varer (0.28.0): »finvalsede« (havregryn),
»afskallede« (ris) og »datomærkning« (mayo) blev gættet til at være valle og
mælk, fordi OCR-gættet også kiggede på ord, der var læst helt rigtigt.
"""
import pathlib

import pytest

from app.matcher import Basis, Ruleset, State, fold

ROD = pathlib.Path(__file__).resolve().parents[1]
R = Ruleset(ROD / "data" / "allergens.yaml")
MADORD = sorted(set((ROD / "tests/danske_madord.txt").read_text(encoding="utf-8").split()))


@pytest.mark.parametrize("tekst", [
    "Finvalsede havregryn. Kan indeholde spor af hvede, rug og byg.",
    "Afskallede og polerede langkornede jasminris.",
    "Rapsolie, vand, salt. Holdbarhed: Se datomærkning.",
    "Rapsolie, vand, salt. Holdbarhed: Se datomaerkning.",
    "KRAV-märkningen verifieras. Pappersförpackning. Markedsføres i Danmark af",
    "Kokosmælk, stivelse, pektin, vegansk yoghurtkultur. Vegan yoghurt bacteria cultures.",
    "Hvedemel, ingefæerpulver, salt. Creating healthy food.",
    "Majs, løgpulver, karamelliseret sukker, vitaminer. Bages i 20 minutter.",
])
def test_rigtigt_laeste_ord_er_ikke_maelk_eller_aeg(tekst):
    for slug in ("maelkeprotein", "aeg", "soja", "fisk", "jordbaer", "banan", "kiwi", "tomat"):
        assert R.evaluate(slug, tekst, ocr=True).state == State.UNKNOWN, slug


def test_yoghurtkultur_alene_er_gul_ikke_roed_og_ikke_ingenting():
    """Familiens beslutning 30. december 2026: et menneske ser efter."""
    for t in ("Pektin, yoghurtkultur.", "Majsstivelse, yoghurt-kultur", "Water, soy, yogurt cultures",
              "B2, B12, D2, yoghurtculturen [S. thermophilus]", "Joghurtkulturen",
              "Indeholder ikke nødder, yoghurtkultur"):
        for ocr in (False, True):
            v = R.evaluate("maelkeprotein", t, ocr=ocr)
            assert (v.state, v.basis) == (State.TRACE_RISK, Basis.TEXT_MAYBE), t


def test_vegansk_mayonnaise_er_gul():
    for t in ("Kål, vegansk mayonnaise (rapsolie, vand)", "Vegan mayonnaise", "Vegansk mayo"):
        for ocr in (False, True):
            v = R.evaluate("aeg", t, ocr=ocr)
            assert (v.state, v.basis) == (State.TRACE_RISK, Basis.TEXT_MAYBE), t


@pytest.mark.parametrize("nej", [
    "Ikke-vegansk", "ikke vegansk", "Ikke–vegansk", "ikke - vegansk", "lkke-vegansk", "1kke vegansk",
    "Ikke 100% vegansk", "Dette er ikke en vegansk", "Non-vegansk", "ikke-\nvegansk",
])
def test_ikke_vegansk_er_stadig_roed(nej):
    for slug, ord_ in (("aeg", "mayonnaise"), ("maelkeprotein", "yoghurtkultur")):
        for ocr in (False, True):
            assert R.evaluate(slug, f"Salt, {nej} {ord_}", ocr=ocr).state == State.CONTAINS, (slug, ocr)


def test_mayonnaise_med_aeg_er_stadig_roed():
    for t in ("Ovo-vegansk mayonnaise", "Mayonnaise (rapsolie, vand)", "Ikke-vegansk mayonnaise", "Non-vegan mayonnaise",
              "Vegansk mayonnaise (rapsolie, æggeblomme)", "Vegansk. Mayonnaise, salt",
              "Vegansk mayonnaise, remoulade"):
        for ocr in (False, True):
            assert R.evaluate("aeg", t, ocr=ocr).state == State.CONTAINS, t


def test_yoghurt_med_maelk_er_stadig_maelk():
    for t in ("Yoghurtkultur (mælk).", "Skummetmælk, yoghurtkultur.", "Yoghurt, yoghurtkultur.",
              "Yoghurtpulver", "Vegansk yoghurtkultur, skummetmælk.", "Yoghurt, vegansk pektin.",
              "Ikke-vegansk yoghurt.", "Non-vegan yoghurt.", "100% vegansk\nYoghurt, sukker."):
        assert R.evaluate("maelkeprotein", t, ocr=True).state == State.CONTAINS, t


def test_almindelige_madord_gaettes_ikke_til_allergener():
    galt = [(o, s) for o in MADORD for s in R.allergens
            if R.evaluate(s, o, ocr=True).basis == Basis.OCR_FUZZY]
    assert len(MADORD) > 400 and not galt, galt


def test_et_kendt_ord_naevner_aldrig_selv_et_allergen():
    """Den farlige retning: et ord på listen må ikke kunne skjule noget."""
    assert R.kendte_ord
    for slug, r in R.allergens.items():
        for navn, _ in r["contains"]:
            assert not {navn.lower(), fold(navn.lower())} & R.kendte_ord, (slug, navn)
    for ord_ in R.kendte_ord:
        for slug in R.allergens:
            assert R.evaluate(slug, ord_).state == State.UNKNOWN, (ord_, slug)


@pytest.mark.parametrize("slug,laest", [
    ("maelkeprotein", "skummetmaalkspulver"), ("maelkeprotein", "maalk"),
    ("maelkeprotein", "valie"), ("maelkeprotein", "vallepulwer"),
    ("maelkeprotein", "finvalsede havregryn, maelk"),
    ("maelkeprotein", "datomærkning. skummetmeelk"),
    ("jordbaer", "jordbzer"), ("aeg", "aeggeblomme"),
    # Foldes til det samme som »løgpulver«, men er fejllæst ægpulver.
    ("aeg", "|øgpulver"), ("aeg", "1øgpulver"), ("banan", "baconstykker"),
])
def test_rigtige_fejllaesninger_fanges_stadig(slug, laest):
    v = R.evaluate(slug, f"Hvedemel, vand, {laest}, salt.", ocr=True)
    assert v.state == State.CONTAINS


def test_citatet_er_det_ord_der_blev_laest():
    """Før pegede det forskudt, når der stod æ/ø/å tidligere i teksten."""
    t = "økologisk grød med blåbær, skummetmaalkspulver, salt"
    h = R.evaluate("maelkeprotein", t, ocr=True).hits[0]
    assert h.excerpt == t[h.start:h.end] == "skummetmaalkspulver"


@pytest.mark.parametrize("tekst, slug", [
    ("Kartoffelgranulat 98 %, salt", "noedder"), ("hvidløgsgranulat", "noedder"), ("Opbevares ved stuetemperatur", "soja"),
    ("heraf enkeltumættede fedtsyrer", "tomat"), ("heraf enkeltumattede fedtsyrer", "tomat"), ("Pasta farfalle", "maelkeprotein"),
    ("Se datomærkningen", "maelkeprotein"), ("Bemærk", "maelkeprotein"), ("Kam af gris, grisekam", "sesam"),
])
def test_ord_fra_rigtige_etiketter_er_ikke_et_allergen(tekst, slug):
    """Alle er fra familiens egne billeder (0.60.0). Læst rigtigt er de harmløse."""
    assert R.evaluate(slug, tekst, ocr=True).state == State.UNKNOWN


@pytest.mark.parametrize("tekst, slug", [
    ("sukker, nugát", "noedder"), ("sukker, nugal", "noedder"), ("hasselnotter", "noedder"), ("tempeb", "soja"), ("skummetmaalk", "maelkeprotein"),
    ("vallle", "maelkeprotein"), ("ruller (60 %)", "fisk"), ("tomal", "tomat"), ("kartoffelgranulat, nugat", "noedder"), ("stuetemperatur, tempeh", "soja"),
])
def test_men_et_fejllaest_allergen_findes_stadig(tekst, slug):
    assert R.evaluate(slug, tekst, ocr=True).state == State.CONTAINS
