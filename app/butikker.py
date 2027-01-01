"""
Hvor kan varen købes? Til mappen på papir, så den også kan bruges som indkøbsliste (0.77.0).

Tre veje ind: et menneske siger det, hun scanner i butikken, eller kædens eget navn står på pakken.
Det har aldrig noget at gøre med, om varen er sikker (se test_butikken_roerer_ikke_dommen).
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable
from functools import lru_cache

BUTIKKER = ("REMA 1000", "Netto", "føtex", "Bilka", "365discount", "SuperBrugsen", "Kvickly", "Coop", "Lidl", "MENY", "SPAR",
            "Min Købmand", "Løvbjerg", "nemlig.com", "Apotek", "Helsekost")
NU_TIMER = 3        # så længe gælder »jeg står i butikken«. Glemmes det, får resten af ugens varer ikke den forkerte

_DAGROFA = ("MENY", "SPAR", "Min Købmand")
# Kædernes egne varer: kun hvor kæden eller dens eget mærke står på pakken. Undersøgt 1. januar 2027; ingen kæde har
# et åbent opslag på stregkode. Tallet skal med i REMA 1000, og læseren ser tit 0 som o.
# Nettos egne varer hedder ØGO, Egelykke og næmt, og der står »for Netto, netto.dk« bagpå. »Netto: 400 g« og
# »Nettovægt« står på næsten alt, så ordet alene tæller ikke, og »400 g netto. DK-ØKO-100« er ikke en adresse. Målt på 103 rigtige varer, se tests/test_butikker.py.
_FOR = r"\bf(?:or|ür)\s*:?\s+"
PAA_PAKKEN = tuple((re.compile(rx, re.I), b) for rx, b in (
    (r"\brema\s*[-.]?\s*1\s?[0o]{3}\b", ("REMA 1000",)),
    (_FOR + r"netto(?:\s*,|\s+aps\b)|(?<![\w.])(?:www\.)?netto\.(?:d[ke]|\s?dk)\b(?!\s?-)|(?:^|\n)\s*netto,\s*(?:dk-?\s?\d{4}|$)", ("Netto",)),
    (r"\bcoop\s+danmark\b|\b[äa]nglamark\b|\bcoop\.\s?dk\b|" + _FOR + r"coop\b", ("Coop",)), (r"\blidl\b", ("Lidl",)),
    (_FOR + r"(?:f[øo]tex|bilka|salling\s+group)\b", ("føtex", "Bilka")),
    (r"\bdagrofa\b|\bfirst\s+price\b|\bgestus\b", _DAGROFA), (r"\blevevis\b", ("føtex", "Bilka"))))
# Kun når det ER mærket: »budget« og »salling« står også i almindelig tekst.
MAERKER = {"rema 1000": ("REMA 1000",), "rema1000": ("REMA 1000",), "rema": ("REMA 1000",), "coop": ("Coop",), "änglamark": ("Coop",), "x-tra": ("Coop",),
           "xtra": ("Coop",), "irma": ("Coop",), "salling": ("føtex", "Bilka"), "salling øko": ("føtex", "Bilka"), "budget": ("føtex", "Bilka"),
           "levevis": ("føtex", "Bilka"), "princip": ("føtex", "Bilka"), "øgo": ("Netto",), "first price": _DAGROFA, "gestus": _DAGROFA,
           "grøn balance": _DAGROFA, "milbona": ("Lidl",), "vemondo": ("Lidl",)}


def paa_pakken(maerke: str | None, tekster: Iterable[str]) -> set[str]:
    ud = {b for m in (maerke or "").split(",") for b in MAERKER.get(" ".join(m.lower().split()), ())}
    for t in tekster:
        ud |= _i_teksten(t or "")
    return ud


@lru_cache(maxsize=5000)
def _i_teksten(t: str) -> frozenset[str]:
    """Husket: »Find vare« spørger om hver vare, hver gang der søges, og teksterne er de samme."""
    return frozenset(b for rx, butikker in PAA_PAKKEN if rx.search(t) for b in butikker)


def i_orden(butikker: Iterable[str]) -> list[str]:
    b = set(butikker)
    return [x for x in BUTIKKER if x in b]


def gaelder(nu_butik: str | None, til: dt.datetime | None, fast: str | None, nu: dt.datetime) -> tuple[str | None, bool]:
    """(butikken, det, der scannes nu, får; står hun i den). Den midlertidige går forud, til den udløber."""
    if nu_butik in BUTIKKER and til is not None and til > nu:
        return nu_butik, True
    return (fast if fast in BUTIKKER else None), False
