"""Navnet er det, der står størst på forsiden (0.59.0). Opdigtede pakker, tegnet som læseren giver dem."""
import types

import pytest

from app import main as m
from app.stortnavn import stort_navn


def er_mad(o):
    return m.gruppe(o, m._soegenoegle) != m.ANDET


def pakke(*linjer):
    """(tekst, højde i procent), oppefra og ned, midt på pakken."""
    ud, y = [], .12
    for t, h in linjer:
        h /= 100
        ud.append({"t": t, "s": .95, "h": h, "b": min(.9, h * .55 * len(t)), "x": .5, "y": round(y + h / 2, 3)})
        y += h * 1.25
    return ud


@pytest.mark.parametrize("linjer, navn", [
    # Et ord, ingen har skrevet på en liste
    ([("MORTADELLA", 10), ("Produced in Italy", 2.5)], "Mortadella"),
    # Delt over flere linjer
    ([("COCKTAIL", 8), ("POLSER", 8), ("200 g", 3)], "Cocktailpølser"),
    ([("HAM", 11), ("BURGER", 11), ("RYG", 11)], "Hamburgerryg"),
    ([("JAS", 14), ("MIN", 13), ("RIS", 15)], "Jasminris"),
    ([("REMOU", 10), ("LADE", 12)], "Remoulade"),
    # Men to ord er to ord
    ([("ROGET", 8), ("MEDISTER", 7)], "Røget medister"),
    ([("OKOLOGISK", 5), ("PERLEBYG", 5.5)], "Økologisk perlebyg"),
    # Mærket er størst, men er ikke navnet, også når det er læst forkert
    ([("OGC", 18), ("ØKOLOGISKE", 6), ("KIKERTER", 6)], "Økologiske kikærter, ØGO"),
    ([("Egelykke", 12), ("KALKUN", 11), ("BRYST", 11)], "Kalkunbryst, Egelykke"),
    ([("BACON", 9.6), ("ITERN", 9.2), ("REMA1000", 3)], "Bacon i tern, REMA 1000"),
    # Løfter, vægt og bedst før er ikke et navn, heller ikke når de er store
    ([("Serveringsforslag", 14), ("30.04.26", 9), ("SKINKE", 7), ("400 g", 9)], "Skinke"),
    ([("KODP0LSE", 7), ("60% genanvendt plast", 12)], "Kødpølse"),
])
def test_navnet_er_det_stoerste(linjer, navn):
    assert stort_navn(pakke(*linjer), er_mad) == navn


@pytest.mark.parametrize("linjer", [[], [("Hjerte", 8)], [("5 701234 567890", 20)], [("www.eksempel.dk", 9)], [("X", 30)]])
def test_hellere_intet_end_noget_forkert(linjer):
    assert stort_navn(pakke(*linjer), er_mad) is None


def test_jeres_egne_maerker_taeller_ogsaa():
    l = pakke(("Bageriet Nord", 14), ("RUGBROD", 7))
    assert stort_navn(l, er_mad, ["Bageriet Nord"]) == "Rugbrød, Bageriet Nord"


def test_et_ord_paa_den_anden_side_af_pakken_er_ikke_med():
    l = [*pakke(("SKINKE", 9)), {"t": "Vinder", "s": .9, "h": .08, "b": .2, "x": .5, "y": .85}]
    assert stort_navn(l, er_mad) == "Skinke"


def test_maalene_er_dele_af_billedet_og_de_stoerste_foerst():
    o = pytest.importorskip("ocr_service.main")
    r = types.SimpleNamespace(boxes=[[(0, 0), (100, 0), (100, 20), (0, 20)], [(0, 100), (400, 100), (400, 180), (0, 180)]],
                              txts=["lille", "STOR"], scores=[.9, .8])
    d = o.maal(r, (800, 1000))
    assert [x["t"] for x in d] == ["STOR", "lille"]
    assert (d[0]["h"], d[0]["b"], d[0]["x"], d[0]["y"]) == (.08, .5, .25, .14)
