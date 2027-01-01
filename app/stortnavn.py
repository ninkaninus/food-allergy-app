"""
Varens navn er det, der står STØRST på forsiden (0.59.0).

Læseren siger, hvor høj hver linje er, og hvor den står. Før så appen kun ordene, og så
måtte den kende dem i forvejen: »Mortadella« og »Jamón Serrano« gav intet, og »COCKTAIL /
PØLSER« blev til »Pølser«. Målt på 148 rigtige forsider med kendt navn: 47 rigtige bud før
(og 21 gange intet), nu 85. Billederne er familiens egne og er ikke i repoet.

Stadig kun et bud. Et navn bliver gemt af et menneske, aldrig af sig selv.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections.abc import Callable, Iterable

# Mærker fra hylderne. De står tit med større bogstaver end navnet og er det ikke.
MAERKER = (
    "ØGO", "REMA 1000", "Coop", "Änglamark", "Irma", "Xtra", "Salling", "Budget", "Premieur", "Egelykke", "Vemondo",
    "Milbona", "Dulano", "Leksands", "Wasa", "Finn Crisp", "Naturli'", "Oatly", "Alpro", "Arla", "Lurpak", "Thise", "Spir",
    "Tulip", "Pålækker", "GØL", "3-Stjernet", "Den Grønne Slagter", "Stryhns", "Andersen", "Hanegal", "Højer", "Aalbæk", "Smagen af Aarhus",
    "Minimum", "La Campagna", "Casa Modena", "Fresh and Easy", "Fam. Jacobsen's", "Slagter Lampe", "Leif Henriksen",
    "Bådsmand", "Skagenfood", "Polar", "Løgismose", "Unifood", "Don Peppino", "Bragagnolo", "Barilla", "De Cecco", "Casamore",
    "Humlum", "Schulstad", "Kohberg", "Hatting", "Bakersfield", "Lunter", "Hellmann's", "Graasten", "Bähncke", "Heinz", "K-Salat",
    "Beauvais", "Spangsberg", "Carletti", "Haribo", "Toms", "Marabou", "Ferrero", "Pågen", "Karen Volf", "Dr. Oetker", "Næmt",
    "Brunchy", "Friland", "Santa Maria", "Knorr", "Maggi", "Mutti", "Polenghi", "Finton's", "Lise", "Foodmood",
)
# Sådan læses et par af dem, når bogstaverne er tegnet.
_LAEST = {"ogc": "ØGO", "ogo": "ØGO", "dgo": "ØGO", "og0": "ØGO", "dg": "ØGO", "hain": "Hanegal", "rema": "REMA 1000"}
# Ord for mad, som hylderne (grupper.py) ikke kender.
_MAD = re.compile(r"fusil|rigaton|paccheri|radiator|elicoidal|farfalle|penne|tofu|perlebyg|basmati|jasmin|mortadella|serrano|jam[oó]n|prosciutto|parma|"
                  r"salami|pizza|sesam|linser|dressing|fraiche|creme|krydderi|knapper|vekao|surdej|pizzabund|medister|m[øo]rbrad|limone|citron|barista|slices|"
                  r"kiks|gifflar|dej\b|frø\b|spread|mayo|remoulade|hummus|rogn|soybean|edamame", re.I)
# Læst uden streg og ring: kun som del af ord, der ikke findes uden.
_RET = tuple((re.compile(a, re.I), b) for a, b in (
    (r"p[o0]lse", "pølse"), (r"\br[o0]g(et|ede)\b", r"røg\1"), (r"(?<=.)br[o0]d\b", "brød"), (r"\bbr[o0]d", "brød"), (r"\b[o0]kologisk", "økologisk"),
    (r"\bs[o0]nderjysk", "sønderjysk"), (r"\bj(?:e|ae)ger", "jæger"), (r"\bgr[o0]n(?=land|sag|t|ne\b|kål)", "grøn"), (r"sm[o0]r\b", "smør"),
    (r"\bk[o0]d(?=p|b|s|\b)", "kød"), (r"m(?:ae|e)lk\b", "mælk"), (r"kik(?:e|ae)rt", "kikært"), (r"\bt(?:e|ae)rte", "tærte"), (r"kn(?:e|ae)k", "knæk"),
    (r"\bk(?:o|ø)ldr[o0]g", "koldrøg"), (r"\bvarmr[o0]g", "varmrøg"), (r"b(?:ae|e)r\b(?<=[a-zæøå]{4}..)", "bær"), (r"fr[o0]\b(?<=[a-zæøå]{3}fr.)", "frø"),
    (r"\bm[o0]rbrad", "mørbrad"), (r"\bm[o0]rk(?=e?\b|t\b)", "mørk"), (r"p[aå]l(?:ae|e)g", "pålæg"), (r"\bfl[o0]de", "fløde"), (r"n[o0]d(?=d|e)", "nød"),
    (r"\b[li|](?=(?:tern|lage|skiver|vand|stykker|strimler)\b)", "i "), (r"(?<=[a-zæøå])\s*i (?=strimler)", " "),
    (r"\bl[o0]g\b", "løg"), (r"\b[a]eg\b", "æg"), (r"overtr(?:e|ae)k", "overtræk"),
))
# Andet led i et sammensat ord, delt over to linjer: »HAM / BURGER / RYG«.
_LED = ("pølse", "pølser", "ryg", "bryst", "postej", "leverpostej", "tern", "strimler", "dej", "brød", "mælk", "drik", "fløde", "margarine",
        "smør", "knapper", "plader", "burger", "filet", "skinke", "spegepølse", "frikadeller", "brad", "rogn", "lade", "gryn", "skruer", "mel",
        "olie", "steg", "topping", "bund", "boller", "flager", "saft", "ris", "salat", "snitter", "kager", "chips")
# Et tillægsord hænger ikke sammen med det næste: »RØGET / FILET«.
_LOEST = re.compile(r"(?:isk|iske|et|ede|t|ne|e|er|s|and|med|og|af|i)$", re.I)
_BINDER = re.compile(r"^(?:kylling|okse|lever|spege|hamburger|svine|jæger|kalve|skinke|tærte|kage|kokos|havre|plante|rulle|kalkun|fiske|lakse|flæske|"
                     r"kartoffel|surdejs|bage|knæk|rug|pizza|pande|cocktail|mini|ham|remou|mør|parma|overtræks|jasmin|lasagne|pasta|sesam|jordbær)e?$", re.I)
_STOEJ = re.compile(
    r"serv|vorschlag|sugg|f[oö]rslag|producer|produc|prodott|danmark|danish|dansk\b|netto|v[aæe]e?gt|weight|bedst|best|before|f[oø]r\b|holdbar|"
    r"opbevar|ingred|næring|naering|energi|kontroll|certif|garanti|genanvend|plast|emballage|recycl|www|\.dk|\.com|kcal|\bkj\b|protein\b|kilde til|"
    r"rig p[aå]|fri for|fri fra|uden|free|klar til|perfekt|lækker|smag\b|taste|nyhed|new\b|tilbud|spar|pris|pant|økologisk landbrug|landbrug|"
    r"n[øo]glehul|fuldkorn\b.*%|co2|sm[aå]k|frasig|spr[oø]dt|mildt|hverdag|m[aå]ltid|enjoy|conveniente|siden\b|since|est\.|anno|gluten|laktose|"
    r"batch|lot\b|mad fra|tilsat|fedt\b|heraf|kulhydr|m[æae]+ttet|charku|delikat|klassiker|sammensat|genluk|\bfr[il]\b|jubil|specialit|original|k[oø]d\s*fra|fra eu|skiver \||tykkere|dichiarazione|bronz|filiera|essiccazione|trafila|\bmade\b|maestri|salumifici", re.I)
_GOD = re.compile(r"økologisk|laktosefri|glutenfri", re.I)


def fold(s: str) -> str:
    s = s.lower().replace("æ", "ae").replace("ø", "o").replace("å", "a").replace("œ", "ae")
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", s))


def ret(o: str) -> str:
    for rx, til in _RET:
        o = rx.sub(til, o)
    return o


def er_navn_paa_mad(navn: str, er_mad: Callable[[str], bool]) -> bool:
    return er_mad(navn) or _MAD.search(navn) is not None


def _maerke(t: str, kendte: list[tuple[str, str]]) -> str | None:
    f = fold(t)
    if not f:
        return None
    if f in _LAEST:
        return _LAEST[f]
    for navn, m in kendte:
        if f == m or (len(m) > 3 and (difflib.SequenceMatcher(None, f, m).ratio() >= (.86 if len(m) > 7 else .88) or (len(f) > 4 and (m.startswith(f) or m.endswith(f))))):
            return navn
    return None


def stort_navn(linjer: Iterable[dict], er_mad: Callable[[str], bool], maerker: Iterable[str] = ()) -> str | None:
    """`linjer`: t (tekst), h (højde), b (bredde), x og y (midten), alt i dele af billedet, og s (0-1)."""
    kendte = list({fold(m): (m, fold(m)) for m in [*MAERKER, *maerker] if len(fold(m)) > 1}.values())
    maerke, med = None, []
    for l in linjer:
        raa = re.sub(r"(?<=[^\W\d_])0(?=[^\W\d_])", "o", l["t"])        # »KODP0LSE«
        raa = re.sub(r"\s*\d[\d.,/:]*\s*(?:g|kg|ml|cl|l|stk|%)?\b\W*$", "", raa).strip(" .,:;|·•*-–\"'«»()")
        if m := _maerke(raa, kendte):
            maerke = maerke or (m, l["h"])
            continue
        ord_ = re.findall(r"[^\W\d_]+(?:['’\-][^\W\d_]+)*", raa)
        if (l["s"] < .6 or not ord_ or max(map(len, ord_)) < (3 if raa.isupper() else 4) or len(ord_) > 6 or sum(map(len, ord_)) < .6 * len(re.sub(r"\s", "", raa))
                or (_STOEJ.search(raa) and not _GOD.search(raa))):
            continue
        # En lodret streg eller en stregkode læst som tekst er høj og smal.
        if l["b"] < l["h"] * .5 * len(raa) * .25:
            continue
        # Små bogstaver FØR der rettes: ellers blev det til »OKSESPEGEpølse«.
        med.append({**l, "store": raa.isupper(), "o": ret(" ".join(o.lower() if o.isupper() else o for o in ord_))})
    if not med:
        return None

    def mad(o: str) -> bool:
        return er_navn_paa_mad(o, er_mad)

    def vaegt(l: dict) -> float:
        return l["h"] * (2 if mad(l["o"]) else 1) * (0.75 if l["y"] > .85 or l["y"] < .06 else 1)
    foerst = max(med, key=vaegt)
    # De nabolinjer, der er næsten lige så store, hører til navnet.
    valgt, nye = [foerst], [foerst]
    while nye:
        a = nye.pop()
        for l in med:
            if l in valgt or l["h"] < .5 * foerst["h"]:
                continue
            luft = abs(l["y"] - a["y"]) - (l["h"] + a["h"]) / 2
            if luft < .9 * max(l["h"], a["h"]) and abs(l["x"] - a["x"]) < max(.28, (l["b"] + a["b"]) / 2):
                valgt.append(l)
                nye.append(l)
    # Læs dem som linjer: på samme højde fra venstre.
    valgt.sort(key=lambda l: l["y"])
    raekker: list[list[dict]] = []
    for l in valgt:
        if raekker and abs(l["y"] - raekker[-1][0]["y"]) < .5 * min(l["h"], raekker[-1][0]["h"]):
            raekker[-1].append(l)
        else:
            raekker.append([l])
    ordene: list[str] = []
    sidst: dict | None = None
    for l in (l for r in raekker for l in sorted(r, key=lambda l: l["x"])):
        dele = l["o"].split()
        if ordene and sidst is not None and abs(l["h"] - sidst["h"]) < .4 * sidst["h"]:
            a, b = ordene[-1], dele[0].lower()
            # »JAS / MIN / RIS«: en stump på højst tre bogstaver er ikke et ord for sig.
            stump = len(a) <= 3 and a.lower() not in ("med", "og", "til", "af", "i", "la", "tun", "ris")
            if (stump and sidst["store"]) or (b in _LED and (_BINDER.match(a) or not (_LOEST.search(a) or mad(a)))):
                ordene[-1] = a.rstrip("-") + b
                dele.pop(0)
        sidst = l
        for o in dele:
            if o.lower() not in {x.lower() for x in ordene}:
                ordene.append(o)
    if "økologisk" in (alle := [o.lower() for o in ordene]) and "ekologisk" in alle:
        ordene.pop(alle.index("ekologisk"))
    ordene = ordene[:7]
    while ordene and ordene[-1].lower() in ("med", "og", "af", "i", "and", "with", "fra", "&"):
        ordene.pop()
    if not ordene:
        return None
    navn = ret(" ".join(o.lower() if o.isupper() or i else o for i, o in enumerate(ordene)))
    navn = navn[0].upper() + navn[1:]
    # Er det hverken mad eller et helt ord, er intet bedre: »Min«, »Hjerte«.
    if not mad(navn) and len(ordene) == 1 and len(ordene[0]) < 7:
        return None
    if maerke and fold(maerke[0]) not in fold(navn):
        navn += f", {maerke[0]}"
    return navn[:80]
