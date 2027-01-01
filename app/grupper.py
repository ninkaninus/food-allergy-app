"""
Hvilken hylde står varen på? Udledt af navnet, så en scannet vare også har en.

Et ord på dansk hører til dér, hvor det SLUTTER: kokosmælk er en mælk, riskiks
er kiks, og »Jordbær is« er is. Derfor vinder det ord, der slutter sidst i
navnet, og alt efter »med«, »fra« og »i« tæller ikke: skyr med jordbær er skyr.

Rører ALDRIG en dom (se test_gruppen_roerer_ikke_dommen). Den regnes ud, hver
gang der søges, og gemmes ikke: rettes navnet, eller bliver en liste her bedre,
flytter varen sig af sig selv. Ingen AI og intet kald ud af huset. Planen for
det står i docs/plan-kategorisering.md, og ordene her klarede det uden.
"""

from __future__ import annotations

import re
from collections.abc import Callable

ANDET = "Andet"
# Rækkefølgen er den på skærmen. Et ord må kun stå ét sted.
GRUPPER: dict[str, tuple[str, ...]] = {
    "Brød": ("brød", "bolle", "baguette", "flute", "toast", "pita", "ciabatta", "naan",
             "tortilla", "wrap", "bun", "bread", "croissant", "focaccia"),
    "Morgenmad": ("gryn", "müsli", "musli", "granola", "cornflakes", "flakes", "havrefras",
                  "havreringe", "grød"),
    "Pålæg": ("pålæg", "skinke", "salami", "leverpostej", "postej", "rullepølse", "spegepølse",
              "hamburgerryg", "hummus", "marmelade", "syltetøj", "nutella", "honning", "peanut butter",
              "peanutbutter", "jordnøddesmør", "mandelsmør", "smørepålæg"),
    "Mælk, smør og ost": ("mælk", "milk", "drik", "smør", "margarine", "minarine", "butter", "fløde",
                          "smørbar", "plantefedt", "cream", "cuisine", "yoghurt", "yogurt", "skyr",
                          "gurt", "ost", "cheese", "feta", "mozzarella", "æg", "tofu"),
    "Kød og fisk": ("kød", "kylling", "pølse", "bacon", "frikadelle", "filet", "fisk", "fiske", "tun",
                    "laks", "makrel", "torsk", "sild", "rogn", "rejer", "kebab", "fars", "nuggets"),
    "Frugt og grønt": ("tomat", "majs", "ærter", "bønner", "bønne", "kikært", "linser", "asparges",
                       "spargel", "kartof", "gulerod", "gulerød", "løg", "ananas", "æble", "pære",
                       "banan", "jordbær", "hindbær", "blåbær", "champignon", "spinat", "broccoli",
                       "agurk", "oliven", "rødbede", "rødkål", "frugt", "grøntsag", "mango", "fersken"),
    "Pasta og ris": ("pasta", "penne", "fusilli", "spaghetti", "spagetti", "makaroni", "macaroni",
                     "lasagne", "tagliatelle", "farfalle", "fettuccine", "tortellini", "ravioli",
                     "gnocchi", "nudler", "nudel", "ris", "rice", "bulgur", "couscous", "quinoa"),
    "Sauce og krydderier": ("sauce", "sovs", "mayo", "mayonnaise", "remoulade", "ketchup", "dressing",
                            "pesto", "sennep", "bouillon", "fond", "krydderi", "suppe", "salsa", "dip",
                            "eddike", "olie", "sojasauce", "karry", "salt", "peber"),
    "Bagning": ("mel", "flour", "stivelse", "sukker", "bagepulver", "natron", "gær", "husblas"),
    "Kiks og kager": ("kiks", "digestive", "cookie", "småkage", "kage", "muffin", "gifflar", "brownie",
                      "cracker", "biscuit", "knækbrød", "vaffel", "vafler", "cake", "tærte", "dej"),
    "Snacks og slik": ("chips", "popcorn", "nachos", "snack", "nødder", "mandler", "rosiner", "chokolade",
                       "chocolate", "slik", "vingummi", "lakrids", "bolsje", "karamel", "skumfidus",
                       "flødebolle", "bar", "proteinbar", "müslibar", "is", "sorbet", "ispind", "vaniljeis",
                       "flødeis"),
    "Drikkevarer": ("saft", "juice", "nektar", "most", "sodavand", "cola", "vand", "kakao", "kaffe",
                    "te", "tea", "tee", "iste", "øl", "vin", "smoothie", "lemonade", "limonade"),
}
# Kun som helt ord: »hakkete« er ikke te, og »anis« er ikke is.
HELE = frozenset({"is", "te", "tee", "øl", "bar", "vin", "vand", "salt", "dip", "tun", "bun", "fond",
                  "cream", "æg", "gær"})
# Oftest smagen, ikke varen: »yoghurt jordbær« er yoghurt, »chips løg« er chips.
# De bestemmer kun, når navnet ikke siger andet.
SMAG = frozenset(GRUPPER["Frugt og grønt"]) | {
    "chokolade", "chocolate", "kakao", "karamel", "lakrids", "honning", "nødder", "mandler", "rosiner",
    "salt", "peber", "karry", "krydderi", "sukker", "salsa"}
KLIP = re.compile(r"\s(?:med|m|fra|i|with|in|uden|u|til|af)\s")


def _moenster(ord_: str, helt: bool) -> re.Pattern:
    k = re.escape(ord_)
    # Først eller sidst i et ord, også bøjet. Midt i kun, når det er langt nok
    # til ikke at være et tilfælde.
    boej = r"(?:e|er|en|et|erne|ene|ne|r|s)?(?![^\W_])"
    fri = r"(?<![^\W_])"
    return re.compile(f"{fri}{k}{boej}" if helt
                      else f"{fri}{k}|{k}{boej}" + (f"|{k}" if len(ord_) > 4 else ""))


_CACHE: dict[Callable, list] = {}


def gruppe(navn: str | None, noegle: Callable[[str], str]) -> str:
    """`noegle` er søgningens egen (æ/ø/å-tolerant), så »smor« og »smør« er ens."""
    return slags(navn, noegle)[0]


def slags(navn: str | None, noegle: Callable[[str], str]) -> tuple[str, str]:
    """Hylden, og ordet, der afgjorde den: (»Pålæg«, »leverpostej«). Uden et ord: (»Andet«, »«)."""
    if noegle not in _CACHE:
        _CACHE[noegle] = [(g, o in SMAG, len(noegle(o)), _moenster(noegle(o), o in HELE), o)
                          for g, ordene in GRUPPER.items() for o in ordene]
    t = noegle(KLIP.split((navn or "").replace("/", " ").lower()[:200], maxsplit=1)[0])
    bedst = (False, 0, 0, ANDET, "")
    for g, smag, laengde, rx, o in _CACHE[noegle]:
        for m in rx.finditer(t):
            bedst = max(bedst, (not smag, m.start() + laengde, laengde, g, o), key=lambda b: b[:3])
    return bedst[3], bedst[4]


# --- et navn til en vare, der ikke har et -----------------------------------

# Det, en ren vare også har i sig: »kikærter, vand, salt« er kikærter.
_TILBEHOER = re.compile(r"vand|(?:jod|hav)?salt(?: tilsat jod)?|antioxidant.*|surhedsregulerende.*|e ?\d{3}.*")


def gaet_navn(ingredienser: str | None) -> str | None:
    """
    Hvad er det nok? Kun hvor listen selv siger det tydeligt. Et gæt, et menneske
    skal godkende; er vi i tvivl, er intet navn bedre end et forkert.
    """
    t = re.split(r"\.(?!\d)", " ".join((ingredienser or "").lower().split()))[0]
    led = [re.sub(r"^[\d.,]*\s*%?\s*|\s*[\d.,]+\s*%|\([^)]*\)?|[*+]", "", x).strip()
           for x in re.split(r",(?!\d)", t)]
    led = [x for x in led if x]
    if not led:
        return None
    haever = re.search(r"gær|surdej", t)
    rug = re.search(r"rug(?:sigte)?mel|rugkerne", t[:60])
    if haever and rug and "hvedemel" not in t[:rug.start()]:
        return "Rugbrød"
    if (re.search(r"(?:raps|sol(?:sikke)?|palme|kokos|shea)olie", led[0]) and "vand" in led[1:4]
            and "emulgator" in t and not re.search(r"æg|mel\b", t)):
        return "Margarine"
    rest = [x for x in led if not _TILBEHOER.fullmatch(x)]
    if re.search(r"\b(?:se|ingen|bagside\w*|indeholder|spor|fri|uden|ingredienser|ingredients)\b", t):
        return None         # en henvisning, ikke en liste
    ord_ = r"(?:[a-zæøå-]{2,} ){0,3}[a-zæøå-]{3,}"
    if len(rest) == 1 and re.fullmatch(ord_, rest[0]):
        return rest[0].capitalize()
    if len(rest) == 2 and all(re.fullmatch(r"(?:økologisk[et]? )?[a-zæøå]+mel(?: [a-z])?", x) for x in rest):
        a, b = (re.sub(r"økologisk[et]? | [a-z]$", "", x) for x in rest)
        return f"{a.capitalize()} og {b}"
    return None
