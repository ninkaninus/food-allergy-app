"""
Ord fra et billede af forsiden, som varens navn kan sættes sammen af.

En vare uden navn kan ikke søges frem. Navnet står på forsiden med store
bogstaver, men læseren ved ikke, hvilke af ordene der ER navnet, og et forkert
navn, der gemmer sig selv, er værre end intet. Så ordene er forslag, der skal
trykkes på. Målt på familiens 22 forsider: navnets ord var med på 21; den sidste
har skrift, der er tegnet i hånden.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

MAKS = 8
# Står på forsiden af hver anden pakke og er aldrig navnet.
STOEJ = frozenset("""
    dansk danmark danske produceret netto vægt nettovægt drænet serveringsforslag
    stats kontrolleret statskontrolleret italien tyskland sverige brand perfekt
    velegnet vores mindst holdbar bedst før max ingredienser næringsindhold
    ilage vægt vegt egt gel liter mle drjenet
""".split())
ENHED = frozenset(("g", "kg", "ml", "cl", "dl", "l", "stk"))
# Småord i en reklamesætning (»til dine pastaretter«), aldrig i et navn.
SAETNING = frozenset("vores til dine din dem som er har kan på fra uden for eller en et den the be".split())
# ø og å læses tit uden streg og ring, og æ som ae. Kun kendte ord rettes:
# »paella« og »Michael« skal blive ved med at være det.
AE = {a.replace("æ", "ae"): a for a in (
    "mælk", "kikært", "æble", "pære", "jordbær", "hindbær", "blåbær", "solbær", "bær", "ærter", "gær",
    "tærte", "kærne", "pålæg", "sæson", "stikkelsbær", "kirsebær", "brombær", "hyldebær", "tranebær")}
LOEFTE = re.compile(r"\b(?:fri\s+f(?:or|ra)|uden|free\s+from|indeholder|utan|uten)\b", re.I)
LOVET = re.compile(r"(?:mælk|maelk|malk|melk|mjölk|laktose|æg|aeg|gluten|soja|nød|nod|jordnød|jordnod|sesam|fisk|hvede|jordbær|jordbaer|banan|sukker|tilsat|tilsætning|palmeolie|kasein|konservering|farvestof|parfume|og|eller|and|$)", re.I)
KORTE = frozenset(("æg", "is", "te", "øl"))
RET = {"okologisk": "økologisk", "okologiske": "økologiske", "smor": "smør", "brod": "brød",
       "rugbrod": "rugbrød", "log": "løg", "kod": "kød", "flode": "fløde", "gron": "grøn",
       "gronne": "grønne", "rod": "rød", "roget": "røget", "sod": "sød", "bonner": "bønner", "fuldkornsbrod": "fuldkornsbrød",
       "nodde": "nødde", "nodder": "nødder", "tor": "tør", "palaeg": "pålæg"}


def _ord(raa: str) -> str:
    o = raa.lower().replace("à", "å").replace("ã", "å")
    o = RET.get(o, o)
    o = "æg" if o == "aeg" else o
    for ae, ret in AE.items():
        o = o.replace(ae, ret)
    # REMA og KarenVolf er navne; de store bogstaver er deres egne.
    return raa if raa != raa.upper() and raa != raa.lower() and o == raa.lower() else o


def forslag(tekst: str | None) -> list[str]:
    ud: list[str] = []
    lovet = nyt = False
    for linje in (tekst or "").splitlines():
        # »FRI FOR / MÆLK / ÆG«: det, varen IKKE er, må ikke blive dens navn. Listen
        # slutter ved det første, der ikke er noget, man lover fri for.
        if LOEFTE.search(linje):
            lovet = nyt = True
            continue
        # Den første linje efter løftet hører altid med, også når ordet er ukendt.
        if lovet and (nyt or all(LOVET.match(o) for o in re.findall(r"[^\W\d_]+", linje))):
            nyt = nyt and not linje.strip()
            continue
        lovet = False
        ordene = re.findall(r"[^\W\d_]+(?:['’\-&][^\W\d_]*)*", linje)
        ordene = [_ord(o.strip("-&'’")) for o in ordene]
        # »400 g | 50 % FRUGT« er vægt og andel, ikke »g frugt«.
        if re.search(r"\d\s*%", linje):
            continue
        ordene = [o for o in ordene if o.lower() not in ENHED]
        # En linje med mange ord er reklame eller tekst, ikke navnet.
        if not ordene or len(ordene) > 3 or not any(len(o) > 2 or o in KORTE for o in ordene):
            continue
        smaa = {o.lower() for o in ordene}
        if smaa & STOEJ or (len(ordene) > 1 and smaa & SAETNING):
            continue
        navn = " ".join(ordene)
        if navn.lower() == "rema":
            navn = "REMA 1000"
        if navn.lower() not in {u.lower() for u in ud}:
            ud.append(navn)
        if len(ud) == MAKS:
            break
    return ud


# Ord, der hører til et varenavn uden selv at være varen.
TILLAEG = frozenset("""
    økologisk økologiske hakkede flåede finvalsede grovvalsede langkornede fuldkorn fuldkorns blandet
    classic original deluxe plante havre kokos soja mandel vanilje estragon hvid mørk lys grov fin glutenfri
    abrikos stikkelsbær kirsebær brombær solbær ribs hyldebær rabarber appelsin citron lime tranebær hasselnød kokosnød
    laktosefri vegansk plantebaseret skåret skiver snitter skruer plader kanel hvidløg rosso verde genovese bolognese arrabbiata basilikum
""".split())
# To ord på forsiden, fordi der ikke var plads til ét: »PLANTE / MARGARINE«.
DELT = {"plante": ("margarine", "smør", "fars", "drik"), "kokos": ("mælk", "fløde", "olie"),
        "havre": ("gryn",), "pasta": ("skruer", "rør", "sauce"), "lasagne": ("plader",),
        "asparges": ("snitter",), "jas": ("min",), "jasmin": ("ris",), "rug": ("brød",), "knæk": ("brød",)}


def _ret(o: str) -> str:
    """»vrosso« er rosso med et hjerte foran, læst som et bogstav."""
    lille = o.lower()
    if lille in TILLAEG:
        return o
    return next((t for t in TILLAEG if len(t) > 4 and t in lille and len(lille) - len(t) == 1
                 and not lille.endswith(("s", "e", "t"))), o)


def _saml_delte(ordene: list[str]) -> list[str]:
    ud: list[str] = []
    for o in ordene:
        if ud and o.lower() in DELT.get(ud[-1].lower(), ()):
            ud[-1] += o.lower()
        else:
            ud.append(o)
    return ud


def samlet(ordene: list[str], er_mad: Callable[[str], bool], maerker: Iterable[str] = ()) -> str | None:
    """
    Et helt navn af ordene, til et menneske at godkende: »Økologisk havre kakao«.
    Kun når mindst ét af dem er mad. Resten af forsiden er mærket og reklame, og
    et navn af dét ville se lige så rigtigt ud som et, der passer.
    """
    def ens(a: str, b: str) -> bool:
        return a.lower().strip("'’´`") == b.lower().strip("'’´`")

    maerke = next((m for m in maerker if any(ens(m, o) for o in ordene)), None)
    # Mærket står tit midt imellem: »PASTA / REMA 1000 / SKRUER«.
    ordene = _saml_delte([_ret(o) for o in ordene if not (maerke and ens(maerke, o))])
    med = [o for o in ordene if er_mad(o) or set(o.lower().split()) & TILLAEG]
    if not any(er_mad(o) for o in med):
        return None
    navn = " ".join(med[:4])
    # Mærket står sidst: det er det, der skiller to slags margarine ad på hylden.
    if maerke and maerke.lower() not in navn.lower():
        navn += f", {maerke}"
    return navn[0].upper() + navn[1:]


# --- navnet fra etiketten ----------------------------------------------------

_LISTE = re.compile(r"\b(?:ingredien\w*|zutaten|innehåll\w*|innehall\w*)\s*[:.]?", re.I)
# Slutter en sætning her, er resten før den noget andet end navnet.
_IKKE_NAVN = re.compile(r"\d|netto|v(?:æ|ae|e)gt|opbevar|producer|fremstil|bedst|holdbar|www|\bekr|danmark|a/s|næring|naering|varefakta|"
                        r"allerg|spor af|serv(?:er|ing)|åbn|energi|se dato", re.I)
_SPROG = re.compile(r"^\W*(?:(?:DK|DA|NO|SE|SV|FI|DE|GB|UK|EN)\b[\s/,|:)\].-]*)+")


def fra_etiket(tekst: str | None, er_mad: Callable[[str], bool]) -> str | None:
    """
    Etiketten siger selv, hvad varen er, lige før listen: »Abrikos- og stikkelsbær
    marmelade. Ingredienser: …«. Et bud til et menneske, som de andre. Kun når der er
    et ord for mad i det, og højst to linjer tilbage: længere væk er det en anden tekst.
    """
    linjer = (tekst or "").splitlines()
    for nr, linje in enumerate(linjer):
        m = _LISTE.search(linje)
        if not m:
            continue
        dele: list[str] = []
        for n, l in enumerate([linje[:m.start()], *reversed(linjer[max(0, nr - 3):nr])]):
            l = l.strip(" *•|-–:")
            if not l:
                continue
            # »Laktosefri creme. Læs mere.«: kun den sidste sætning på linjen.
            hel = re.split(r"[.!?](?:\s|$)", l.rstrip(". "))
            l = hel[-1].strip()
            if _IKKE_NAVN.search(l):
                if dele:
                    break
                continue            # »Nettovægt: 400 g« står tit imellem navnet og listen
            dele.insert(0, l)
            if len(hel) > 1 or len(dele) == 2:
                break
        navn = _SPROG.sub("", " ".join(dele)).strip(" .,:;-*")
        navn = re.sub(r"(\w)-(og|och|und)\b", r"\1- \2", navn, flags=re.I)
        ordene = navn.split()
        # Et enkelt bogstav først eller et landekode sidst er rester af noget andet.
        while ordene and len(ordene[0]) == 1:
            ordene.pop(0)
        while ordene and ordene[-1].lower() in ("dk", "se", "no", "fi", "de", "gb", "uk"):
            ordene.pop()
        navn = " ".join(ordene)
        if (not 1 <= len(ordene) <= 7 or len(navn) > 60 or "," in navn or not er_mad(navn)
                or {o.lower() for o in ordene} & {"eller", "heraf", "kan", "indeholder", "se", "rainforest", "alliance", "protein", "salz"}
                or max(len(o) for o in ordene) > 28):
            continue
        navn = " ".join(_ord(o) if o.isalpha() else _ord(o[:-1]) + "-" if o[:-1].isalpha() and o[-1] == "-"
                        else o.lower() if o.isupper() else o for o in ordene)
        return navn[0].upper() + navn[1:]
    return None
