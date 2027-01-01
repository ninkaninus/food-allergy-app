"""
Allergen-matchning mod fritekst-ingredienslister.

Designprincip: motoren afgør ALDRIG at noget er sikkert. Den kan kun sige
"her er noget", "her er måske noget" eller "jeg fandt ingenting" — og det
sidste er ikke det samme som frit. Kun et menneske kan sætte FREE.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field, replace
from enum import Enum
from functools import lru_cache
from pathlib import Path

import yaml

MASK_CHAR = "\u2591"  # ░ — samme længde som det maskerede, så offsets holder

# Ord, der indleder en deklaration. Et spor-span må aldrig løbe hen over
# dem: "kan indeholde spor af nødder ingredienser: mælk" er én sporfrase
# efterfulgt af en ingrediensliste, ikke én lang sporangivelse. Uden det
# maskerede spanet mælken ud af contains-passet, og varen blev gul i
# stedet for rød — under-advarsel, den farlige retning.
# Et landemærke gør det samme: »kan inneholde spor av nøtter DK: hvedemel, smør«.
SPROGKODE = re.compile(
    r"(?<![a-zæøåäö])(?:(?:dk|da|no|nb|se|sv|fi|de|en|gb|uk|nl|fr)\s?[:)]|dk\s)")
SEKTIONSORD = ("ingrediens", "indhold", "sammensætning", "ingredients")
# »Kan indeholde spor af nødder. Indeholder mælk«: det sidste er et fund, ikke et spor.
INDEHOLDER = re.compile(r"(?<![a-zæøåäö])(?:indeholder|inneholder|innehåller|contains|enthält)(?![a-zæøåäö])")

# Open Food Facts har tit kun producentens egen liste: »Farine de blé, beurre, œufs, lait«. Den kan
# reglerne ikke læse, og »fandt ingenting« ville lyde, som om den var tjekket. To af ordene, og
# intet ord fra et sprog, reglerne kender, så siges det i stedet.
FREMMED = re.compile(r"(?<![^\W\d_])(farine|sucre|huile|eau|sel|lait|beurre|œufs?|oeufs?|amidon|farina|zucchero|acqua|olio|latte|burro|uova"
                     r"|frumento|harina|az[uú]car|aceite|agua|leche|huevos?|trigo|mantequilla|farinha|açúcar|água|óleo|leite"
                     r"|suiker|zout|tarwe\w*|boter|eieren|mąka|cukier|woda|sól|olej|mleko|masło|jaja|sokeri|vesi|suola|vehnä\w*|maito\w*|kananmuna\w*)(?![^\W\d_])")
LAESBART = re.compile(r"(?<![^\W\d_])(?:vand|vann|vatten|wasser|sukker|socker|zucker|sugar|salt|salz|flour|oil|\w*(?:mel|mjöl|mehl|olie|olja|olje|öl))(?![^\W\d_])")

# »Fri for mælk og gluten« er pakkens løfte om, at noget IKKE er i. Målt på
# familiens egne plantedrikke: »Fri från/for mjölk/melk/mælk och/og gluten«
# gjorde en mælkefri vare rød. Se _fri_for_spans() for, hvor snævert det læses.
FRI_FOR = re.compile(
    r"(?<![a-zæøå])(?:fri\s*(?:fr[aåáä]n|fra|for)(?:\s*/\s*(?:fr[aåáä]n|fra|for))*"
    r"|free\s+from|frei\s+von)\s*"
)
# Det eneste, der må stå i en sporsætning ved siden af allergener, før familien kan sige,
# at den er i orden. Se _kun_spor().
SPOR_BINDEORD = frozenset(
    "og eller samt andre anden andet spor af små mindre mængder and or och oder und fra".split())
FRI_BINDEORD = frozenset({"og", "och", "and", "und", "eller", "&"})
IKKE = re.compile(
    r"(?<![a-zæøå])(?:[il1|]kke|ikkje|inte|ej|ingen|hverken|næppe|not|non|no|cannot|nicht|kein|aldrig|never)"
    r"(?![a-zæøå])"
)
# Punktummet i en forkortelse slutter ikke sætningen: »kan ikke garanteres 100
# pct. fri for mælk«.
FORKORTELSE = re.compile(r"(?<![a-zæøå])(pct|ca|evt|maks|max|min|f\.eks|bl\.a|inkl|ekskl)\.")
# ... og »ikke« klistret på en undtagelse, der selv er et løfte: »ikke
# glutenfri«, »ikke-vegansk yoghurtkultur«. De andre undtagelser er bare ord
# (»ikke nødvendigt« skal blive ved med at være harmløst).
IKKE_FORAN = re.compile(r"(?<![a-zæøå])(?:ikke|ikkje|inte|ej|not|non|nicht)[ -]?$")
LOEFTE = re.compile(r"fri$|free$|frei$|^vegan|^uden ")
LED_SKEL = re.compile(r"[.,;:()\[\]]")
ORDREST = re.compile(r"[^\s,;.()]*")

# Samme ord, tastet eller læst uden danske tegn: MÆLKEFRI stod som MAELKEFRI
# på et rigtigt foto, og LASAGNEPLADER MED ÆG som MED AEG.
STAVEMAADER = {"æ": "(?:æ|ae)", "ø": "(?:ø|oe)", "å": "(?:å|aa)"}

# Sådan læses de samme tegn af et foto. Målt på 332 rigtige fotos: af 250
# »næringsindhold« stod æ som ae i 70, som a i 21, som e i 17 og som æe i
# 14; hver tredje »kød« var »kod«, og »MANDELSMØR« blev til »MANDELSM0R«.
# Gættet nedenfor (_fuzzy_spans) tåler det i et ord, der står alene, men
# ikke inde i en sammensætning: »malkepulver« og »sodmalkspulver« slap forbi.
LAEST = {
    "æ": "(?:æe?|aæ|ae|a|e)", "ø": "(?:ø|oe|o|0|ö|ó)", "å": "(?:å|aa|a|á|à|ä)",
    "ä": "(?:ä|ae|a|á|à)", "ö": "(?:ö|oe|o|ó|ò)", "ü": "(?:ü|ue|u|ú)",
    "ß": "(?:ß|ss|b)",
}
# Et kort ord (»æg«) kan ikke tåle det samme: »ag« og »eg« er begyndelsen på
# agurk og egnet, og »EG« står i sundhedsmærket på hver anden kødpakke. Dér
# tæller fejlstavningen kun som et helt led i en liste: », eg, salt«.
LED_FOER = r"(?:(?<=[,;:(])|(?<=[,;:(] ))"
LED_EFTER = r"(?= ?(?:[,;.)(]|$))"

# OCR-tolerance.
#
# Tesseract læser 6-punkts tryk på krøllet folie med omkring 90% konfidens,
# og det er ikke godt nok: "skummetmælkspulver" bliver til
# "skummetmaalkspulver" og "jordbær" til "jordbzer". Eksakt matchning
# misser dem begge — altså præcis de to allergener, der stod på pakken.
#
# Løsningen er at folde æ/ø/å ned til ASCII og derefter tillade et par
# tegns afvigelse. "maalk" og folded "maelk" er én redigering fra hinanden.
# Falske positiver er billige her: OCR-resultatet skal alligevel gennem
# et menneske. Falske negativer er det, der gør et barn syg.
FOLD = str.maketrans({
    "æ": "ae", "ø": "oe", "å": "aa", "é": "e", "ü": "u", "ö": "oe", "ä": "ae",
    "0": "o", "1": "l", "5": "s", "@": "o", "|": "l",
    # Accenter, som OCR sætter på af sig selv: »lógpulver«. Uden dem her
    # blev ordet klippet over ved accenten, og resten lignede »ægpulver«.
    "á": "a", "à": "a", "â": "a", "ã": "a", "è": "e", "ê": "e", "ë": "e",
    "í": "i", "ì": "i", "î": "i", "ï": "i", "ó": "o", "ò": "o", "ô": "o",
    "õ": "o", "ú": "u", "ù": "u", "û": "u", "ß": "ss",
})

# Det samme ord, læst uden sine streger og prikker. Målt på 332 rigtige
# fotos: hver tredje »kød« kom ud som »kod«, hver femte »mættede« som
# »mattede«. Bruges KUN til at genkende harmløse ord (kendte_ord).
UDEN_PRIK = str.maketrans({
    "æ": "a", "ø": "o", "å": "a", "ä": "a", "ö": "o", "ü": "u", "é": "e",
    "á": "a", "à": "a", "â": "a", "ã": "a", "è": "e", "ê": "e", "ë": "e",
    "í": "i", "ì": "i", "î": "i", "ï": "i", "ó": "o", "ò": "o", "ô": "o",
    "õ": "o", "ú": "u", "ù": "u", "û": "u",
})


def fold(text: str) -> str:
    """Ensretter danske tegn og de cifre, OCR oftest forveksler med bogstaver."""
    return text.translate(FOLD)


def _edit_distance(a: str, b: str, limit: int) -> int:
    """Levenshtein med tidlig afbrydelse. Returnerer limit+1 hvis for langt."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        best = i
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
            best = min(best, cur[j])
        if best > limit:
            return limit + 1
        prev = cur
    return prev[-1]


def _kendt(ord_: str, kendte: frozenset[str]) -> bool:
    """Er ordet et af de harmløse — læst rigtigt, eller kun uden sin prik?

    »logpulver« er løgpulver, hvor ø'ets streg faldt ud, og »Danmärk« er
    Danmark med en prik for meget. Andet tilgives ikke: »|øgpulver« har et
    helt bogstav forkert og kan lige så godt være ægpulver.
    """
    return ord_ in kendte or ord_.translate(UDEN_PRIK) in kendte


def _fuzzy_spans(
    text: str, patterns: list[str], kendte: frozenset[str] = frozenset()
) -> list[tuple[str, int, int, str]]:
    """
    Finder omtrentlige forekomster af mønstrene i OCR-tekst.

    Returnerer (mønster, start, slut, det-der-faktisk-stod). Kun mønstre på
    mindst fem tegn — kortere ord giver alt for mange tilfældige træf.

    `kendte` er harmløse ord, der er LÆST RIGTIGT: at gætte er til
    fejllæsninger, og »finvalsede« er ikke en fejllæst »valle«. Hele ordet
    skal passe tegn for tegn, og FØR foldning: »|øgpulver« er en fejllæst
    »ægpulver«, men foldes til det samme som løgpulver.
    """
    # Foldning gør æ/ø/å til to tegn. `plads` fører hver position tilbage til
    # den tekst, mennesket ser — ellers citeres det forkerte ord.
    raa = text.lower()
    dele = [fold(c) for c in raa]
    folded = "".join(dele)
    plads = [i for i, d in enumerate(dele) for _ in d] + [len(dele)]
    hits: list[tuple[str, int, int, str]] = []
    words = [
        (plads[m.start()], plads[m.end() - 1] + 1, m.group(0))
        for m in re.finditer(r"[a-zæøå0-9|@]+", folded)
        if not _kendt(raa[plads[m.start()]:plads[m.end() - 1] + 1], kendte)
    ]

    for raw in patterns:
        pat = fold(raw.lower())
        if len(pat) < 5 or " " in raw:
            continue
        limit = 1 if len(pat) < 9 else 2
        n = limit + 1
        stykker = [pat[len(pat) * i // n:len(pat) * (i + 1) // n] for i in range(n)]
        for start, end, word in words:
            # Højst `limit` rettelser kan højst røre `limit` af de `limit + 1` stykker, så
            # mindst ét af dem står uændret i ordet. Gør intet det, er der intet at regne ud.
            if not any(s in word for s in stykker):
                continue
            # Bemærk: der skippes ikke på word == pat. Fuzzy-passet kører
            # først når det eksakte pass fandt nul, og "va11e" er netop
            # et ord, der kun matcher efter foldning.
            candidates = [word]
            # sammensat ord: prøv også vinduer inde i ordet
            if len(word) > len(pat):
                step = max(1, len(pat) // 3)
                candidates += [
                    word[i : i + len(pat)] for i in range(0, len(word) - len(pat) + 1, step)
                ]
            if any(_edit_distance(c, pat, limit) <= limit for c in candidates):
                hits.append((raw, start, min(end, len(text)), text[start:end]))
                break
    return hits


def _afvist(text: str, start: int) -> bool:
    """Siger leddet foran `start`, at det IKKE er vegansk? Også »ovo-vegansk«."""
    foran = LED_SKEL.split(text[max(0, start - 60):start])[-1]
    return bool(IKKE.search(foran)) or foran.endswith(("-", "–", "‑"))


class State(str, Enum):
    CONTAINS = "contains"      # rød: allergenet er fundet
    TRACE_RISK = "trace_risk"  # orange: sporadvarsel eller usikker ingrediens
    UNKNOWN = "unknown"        # grå: ingen data, eller intet fundet i tekst
    FREE = "free"              # grøn: KUN sat manuelt af et menneske


class Basis(str, Enum):
    MANUAL = "manual"                  # menneske har læst emballagen
    OFF_ALLERGEN_TAG = "off_allergen_tag"
    OFF_TRACE_TAG = "off_trace_tag"
    TEXT_MATCH = "text_match"
    TEXT_MAYBE = "text_maybe"
    TRACE_STATEMENT = "trace_statement"      # "kan indeholde spor af mælk"
    TRACE_UNSPECIFIED = "trace_unspecified"  # sporadvarsel uden navn på allergen
    OCR_FUZZY = "ocr_fuzzy"            # omtrentligt match i OCR-tekst
    NO_TEXT = "no_text"                # der var slet ingen ingrediensliste
    NOT_FOUND_IN_TEXT = "not_found_in_text"
    FREMMED_SPROG = "fremmed_sprog"    # listen er på et sprog, reglerne ikke kender
    ANDEN_FAMILIE = "anden_familie"    # en anden families svar: »indeholder« (0.67.0)
    NYT_BILLEDE = "nyt_billede"        # et billede, der er nyere end svaret »fri«, nævner det (0.74.0)
    FLERTAL = "flertal"                # uden login: det, de fleste familier har svaret (0.69.0)


@dataclass
class Hit:
    pattern: str
    start: int
    end: int
    excerpt: str


@dataclass
class AllergenVerdict:
    allergen_slug: str
    state: State
    basis: Basis
    hits: list[Hit] = field(default_factory=list)

    @property
    def is_blocking(self) -> bool:
        return self.state in (State.CONTAINS, State.TRACE_RISK)


def normalize(text: str | None) -> str:
    """Ensretter tekst uden at ændre længden mere end nødvendigt."""
    if not text:
        return ""
    # Bløde bindestreger og tegn uden bredde ses ikke, men delte »mæl\u00adkepulver« i to. Undtagen U+200B: det er et
    # usynligt MELLEMRUM, og uden det blev »salt\u200bmælk« til ét ord, som ingen regel kender.
    t = re.sub("[\u00ad\u200c\u200d\u2060\ufeff]", "", unicodedata.normalize("NFC", text)).replace("\u200b", " ").lower()
    # Open Food Facts markerer allergener med understreger: _mælk_
    t = t.replace("_", " ")
    t = re.sub(r"[*®™†•]", " ", t)
    t = re.sub(r"[\s\u00a0]+", " ", t)
    return t.strip()


def ingredients_hash(text: str | None) -> str:
    """Er det den samme liste? En anden liste kan få en godkendelse til at
    vige, hvis den nævner allergenet — se _foraeldet() i main.py."""
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()[:16]


def _e_numre(fra_til: list[int] | None, laest: bool = False) -> list[tuple[str, re.Pattern]]:
    """
    Alle E-numre i et spænd, med eller uden mellemrum og bogstav: »E102«, »E 160a«,
    »E-150d«. Ikke de firecifrede (»E1422« er stivelse), og ikke »e 150 g«, som er
    EU's mærke for nettovægt og står på næsten hver pakke.

    Fra et foto må et ciffer være læst som et bogstav (»E1O2«, »El02«), men ét skal
    være læst som et tal, ellers er »ello« også et nummer.
    """
    if not fra_til:
        return []
    fra, til = fra_til
    tal = "(?:" + "|".join(str(n) for n in range(fra, til + 1)) + ")"
    if laest:
        som = {"0": "[0o]", "1": "[1il|]", "5": "[5s]", "8": "[8b]"}
        tal = r"(?=[a-z|]{0,2}\d)(?:" + "|".join(
            "".join(som.get(c, c) for c in str(n)) for n in range(fra, til + 1)) + ")"
    return [(f"E{fra}–E{til}", re.compile(_e_nummer(tal) + r"(?: ?[a-h](?![a-zæøå0-9]))?"))]


def _e_nummer(tal: str) -> str:
    """»E220«, »E 220« og »E-220«, men ikke »e 220 g«, som er nettovægt."""
    maal = r"(?!\s*(?:g|gr|gram|kg|mg|ml|cl|dl|l|liter|stk|kcal|kj)(?![a-zæøå]))"
    return r"(?<![a-zæøåéü0-9])e[ .\-–]{0,2}(?:n(?:r|ummer|umre)[.: ]{0,2})?" + tal + r"(?![0-9])" + maal


def _compile(patterns: list[str], laest: bool = False) -> list[tuple[str, re.Pattern]]:
    """
    Kræver ordgrænse FØR mønsteret, men ikke efter.

    Det giver: "mælk" rammer "mælkepulver" (præfiks i sammensat ord)
    men ikke "kokosmælk" (suffiks). Sammensætninger med allergenet bagest
    skal stå eksplicit i listen.

    æ/ø/å må også stå som ae/oe/aa. Det gælder alle lister ens — ellers
    ville »maelkefri« ikke blive maskeret, og »maelk« ikke blive fundet.

    `laest=True` er til tekst fra et foto og tager også fejllæsningerne i
    LAEST med — igen for alle lister ens, så »malkesyre« stadig er en
    undtagelse og ikke bliver til mælk.
    """
    def krop(p: str, kort: dict) -> str:
        return "".join(kort.get(c) or re.escape(c) for c in p)

    out = []
    for p in patterns or []:
        lille = p.lower()
        if e := re.fullmatch(r"e[ -]?(\d{3,4})([a-z]?)", lille):
            # Sådan står de tit på danske pakker: »konserveringsmiddel (E 220)«.
            # Skrevet ud i ét er det aldrig nettovægt: »E322 L« er ikke liter.
            tal = e[1] + (f" ?{e[2]}" if e[2] else "")
            out.append((p, re.compile(rf"(?:(?<![a-zæøåéü0-9])e-?{tal}(?![0-9])|{_e_nummer(tal)})")))
            continue
        rx = krop(lille, STAVEMAADER)
        if laest and len(lille) >= 4:
            rx = krop(lille, LAEST)
        elif laest and set(lille) & set(LAEST):
            rx = f"(?:{rx}|{LED_FOER}{krop(lille, LAEST)}{LED_EFTER})"
        out.append((p, re.compile(r"(?<![a-zæøåéü0-9])" + rx)))
    return out


# Sådan står de alle steder i appen (0.57.0): det mest almindelige først, og de beslægtede ved
# siden af hinanden. Fast, så hånden kan huske den. Før kom de i den orden, databasen gav dem.
ORDEN = (
    "maelkeprotein", "aeg", "gluten", "soja",
    "jordnoed", "noedder", "sesam", "lupin",
    "fisk", "krebsdyr", "bloeddyr",
    "selleri", "sennep",
    "jordbaer", "hindbaer", "brombaer", "abrikos", "fersken", "banan", "kiwi", "avocado", "tomat",
    "sulfit", "farvestof",
)


class Ruleset:
    def __init__(self, path: str | Path):
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        self.allergens: dict[str, dict] = {}
        for a in raw["allergens"]:
            self.allergens[a["slug"]] = {
                "meta": a,
                # `andre_sprog` er contains på svensk, norsk og tysk: de
                # læses præcist, men GÆTTES aldrig — »sahne« er ét bogstav
                # fra lasagne og »käse« ét fra kasse.
                "contains": _compile((a.get("contains") or []) + (a.get("andre_sprog") or []))
                + _e_numre(a.get("e_numre")),
                "gaet": list(a.get("contains") or []),
                # `se_efter` er maybe, der er NAVNGIVET: se skal_ses_efter().
                "maybe": _compile((a.get("maybe") or []) + (a.get("se_efter") or [])),
                "se_efter": frozenset(a.get("se_efter") or []),
                "exclude": _compile(a.get("exclude")),
                # De samme tre lister, som de ser ud i tekst fra et foto.
                "laest": {
                    "contains": _compile(
                        (a.get("contains") or []) + (a.get("andre_sprog") or []), laest=True
                    ) + _e_numre(a.get("e_numre"), laest=True),
                    "maybe": _compile(
                        (a.get("maybe") or []) + (a.get("se_efter") or []), laest=True
                    ),
                    "exclude": _compile(a.get("exclude"), laest=True),
                },
            }
        # Kun rækkefølgen, de vises i. En ny i filen, ingen har givet en plads, kommer sidst.
        self.allergens = dict(sorted(self.allergens.items(), key=lambda a: ORDEN.index(a[0]) if a[0] in ORDEN else len(ORDEN)))
        self.spor_naboer = _compile(raw.get("trace_markers_andre_sprog", []))
        self.trace_markers = _compile(raw.get("trace_markers", [])) + self.spor_naboer
        # Kun til gættet i OCR-tekst; de eksakte regler ser dem aldrig.
        # OCR skriver tit æ som ae, så den stavemåde er også læst rigtigt.
        kendte = [o.lower() for o in raw.get("kendte_ord", [])]
        self.kendte_ord = frozenset(kendte) | {
            o.replace("æ", "ae").replace("ø", "oe").replace("å", "aa") for o in kendte
        } | {o.translate(UDEN_PRIK) for o in kendte}
        self._spor_cache: dict[str, bool] = {}
        self._kun_spor_cache: dict[str, bool] = {}
        # Listen dømmer hver vare forfra, hver gang den åbnes, og næsten intet er ændret.
        self._husket = lru_cache(maxsize=200_000)(self._evaluate)
        self._ligner_husket = lru_cache(maxsize=20_000)(self._ligner)

    # -- intern hjælper -----------------------------------------------------

    def _spor_spans(self, text: str, markoerer=None) -> list[tuple[int, int]]:
        """
        Hvor står sporangivelserne — fra markøren til sætningen slutter.

        "Kan indeholde spor af mælk" er ikke det samme som mælk i
        ingredienslisten, og forskellen betyder noget for dem, der bruger
        appen: nogle tåler spor, andre gør ikke. Derfor skal teksten efter
        markøren behandles for sig.

        Spanet stopper ved punktum eller efter 200 tegn (80 på et nabosprog). Loftet er der,
        fordi OCR taber punktummer: uden det kunne én markør midt i en
        dårligt læst tekst sluge resten af ingredienslisten og gøre et
        rigtigt allergen til "kun spor" — under-advarsel er den farlige
        retning.
        """
        spans: list[tuple[int, int]] = []
        for navn, rx in self.trace_markers if markoerer is None else markoerer:
            # På et nabosprog følger den danske liste tit lige efter. Alle ti på de
            # rigtige fotos sluttede længe før 80 tegn.
            loft = 80 if any(navn == n for n, _ in self.spor_naboer) else 200
            for m in rx.finditer(text):
                slut = len(text)
                for tegn in ".;!":
                    i = text.find(tegn, m.end())
                    if i != -1:
                        slut = min(slut, i)
                sprog = SPROGKODE.search(text, m.end())
                if sprog:
                    slut = min(slut, sprog.start())
                for ord_ in SEKTIONSORD:
                    i = text.find(ord_, m.end())
                    if i != -1:
                        slut = min(slut, i)
                til = min(slut, m.end() + loft)
                if inde := INDEHOLDER.search(text, m.end(), til):
                    slut = inde.start()
                # »kakaosmør (kan indeholde spor af nødder), smør«: parentesen, sporet står i, slutter det.
                dybde = 0
                for i in range(m.end(), min(til, slut)):
                    dybde += (text[i] in "([") - (text[i] in ")]")
                    if dybde < 0:
                        slut = i
                        break
                if slut > m.end() + loft:
                    # Skær aldrig midt i et ord: resten af det blev ikke fundet.
                    slut = max(text.rfind(" ", 0, m.end() + loft), m.end())
                spans.append((m.start(), slut))
        return spans

    def _naevner_allergen(self, tekst: str) -> bool:
        """Nævner sporangivelsen overhovedet et allergen, vi kender?

        Gør den det, er den konkret, og så gælder den kun de nævnte.
        Gør den det ikke ("kan indeholde spor af andre kornsorter"), er
        den vag, og så må alle få den gule advarsel.
        """
        if tekst in self._spor_cache:
            return self._spor_cache[tekst]
        svar = any(
            rx.search(tekst)
            for rules in self.allergens.values()
            for _, rx in rules["contains"]
        )
        if len(self._spor_cache) > 256:
            self._spor_cache.clear()
        self._spor_cache[tekst] = svar
        return svar

    def _fri_for_spans(self, text: str) -> list[tuple[int, int]]:
        """
        Hvor lover pakken, at noget IKKE er i: »fri for mælk og gluten«.

        Det her er den farlige retning, så spanet er snævert: det dækker kun
        allergennavne bundet sammen af og/eller, og stopper ved det første
        andet ord og ved ethvert komma eller punktum. »Fri for gluten mælk,
        sukker« (OCR tabte punktummet før listen) skjuler derfor ikke mælken.
        En skråstreg-gruppe er samme ord på flere sprog (»mjölk/melk/mælk«)
        og tæller, når ét af ordene er et allergen, vi kender. Står der
        »ikke« lige foran (»kan ikke garanteres fri for mælk«), er det
        ingen fritagelse.
        """
        spans: list[tuple[int, int]] = []
        for m in FRI_FOR.finditer(text):
            foran = FORKORTELSE.sub(r"\1 ", text[max(0, m.start() - 160):m.start()])
            saetning = foran.rsplit(".", 1)[-1]
            if IKKE.search(saetning):
                continue
            slut, efter_navn = m.end(), False
            for led in re.finditer(r"[^\s.,;:!()]+|[.,;:!()]", text[m.end():m.end() + 120]):
                dele = [d for d in led.group(0).split("/") if d]
                if dele and all(d in FRI_BINDEORD for d in dele):
                    if not efter_navn:
                        break
                    efter_navn = False
                elif efter_navn or not any(self._er_allergennavn(d) for d in dele):
                    break
                else:
                    efter_navn, slut = True, m.end() + led.end()
            # Fortsætter det med et komma, kan det lige så godt være selve listen:
            # »fri for⏎mælk, sukker, salt« fra to spalter. Så tæller det ikke.
            if slut > m.end() and not re.match(r"\s*(?:\([^)]*\)\s*)?,", text[slut:]):
                spans.append((m.start(), slut))
        return spans

    def samling_skjuler(self, foerste: str, anden: str) -> bool:
        """
        Ville et allergen forsvinde, hvis FOERSTE-⏎ANDEN blev til ét ord?

        Ja, når anden halvdel selv er et allergennavn, og det samlede ord hverken
        fanges (SKUMMET-MÆLK) eller er en kendt undtagelse (KOKOS-MÆLK).
        Anden halvdel og undtagelsen prøves med fotoets stavemåder (TØR-⏎MALK er
        også mælk), men det samlede ord skal fanges PRÆCIST: teksten gemmes og
        læses igen uden dem.
        """
        anden, samlet = anden.lower(), (foerste + anden).lower()

        def rammer(moenstre, ord_):
            return any(rx.match(ord_) for _, rx in moenstre)

        return any(
            rammer(r["laest"]["contains"], anden)
            and not rammer(r["contains"], samlet) and not rammer(r["laest"]["exclude"], samlet)
            for r in self.allergens.values()
        )

    def _er_allergennavn(self, ord_: str) -> bool:
        return any(
            rx.match(ord_)
            for rules in self.allergens.values()
            for _, rx in rules["contains"]
        )

    @staticmethod
    def _mask_spans(text: str, spans: list[tuple[int, int]]) -> str:
        tegn = list(text)
        for a, b in spans:
            tegn[a:b] = MASK_CHAR * (min(b, len(tegn)) - a)
        return "".join(tegn)

    @staticmethod
    def _mask(
        text: str,
        rules: list[tuple[str, re.Pattern]],
        protect: list[tuple[int, int]] | None = None,
        se_efter: frozenset[str] = frozenset(),
    ) -> str:
        """
        Erstatter undtagelser med ░ af samme længde, så offsets bevares.

        `protect` beskytter spans, der allerede er ramt af et længere og mere
        specifikt mønster. Eksempel: undtagelsen "mælkesyre" må ikke maskere
        de første ni tegn af maybe-mønsteret "mælkesyrekultur" og dermed
        gøre det usynligt.

        Et løfte (»glutenfri«, »vegansk yoghurtkultur«) med »ikke« lige foran
        er ingen undtagelse: »ikke glutenfri« skjulte gluten. For »vegansk …«
        og `se_efter` tæller et »ikke« hvor som helst i leddet: »ikke 100 %
        vegansk mayonnaise« har æg i.
        """
        chars = list(text)
        for label, rx in rules:
            loefte = bool(LOEFTE.search(label.lower()))
            for m in rx.finditer(text):
                if loefte and IKKE_FORAN.search(text, max(0, m.start() - 8), m.start()):
                    continue
                if (label in se_efter or label.lower().startswith("vegan")) and _afvist(
                        text, m.start()):
                    continue
                if protect and any(
                    m.start() < pe and ps < m.end() and (pe - ps) > (m.end() - m.start())
                    for ps, pe in protect
                ):
                    continue
                for i in range(m.start(), m.end()):
                    chars[i] = MASK_CHAR
        return "".join(chars)

    @staticmethod
    def _find(text: str, original: str, rules: list[tuple[str, re.Pattern]]) -> list[Hit]:
        hits: list[Hit] = []
        for label, rx in rules:
            for m in rx.finditer(text):
                lo = max(0, m.start() - 28)
                hi = min(len(original), m.end() + 28)
                hits.append(
                    Hit(
                        pattern=label,
                        start=m.start(),
                        end=m.end(),
                        excerpt=original[lo:hi].strip(),
                    )
                )
        # dedupliker overlappende træf, behold længste mønster
        hits.sort(key=lambda h: (h.start, -(h.end - h.start)))
        kept: list[Hit] = []
        for h in hits:
            if not any(k.start <= h.start and h.end <= k.end for k in kept):
                kept.append(h)
        return kept

    # -- offentligt API -----------------------------------------------------

    def evaluate(
        self,
        allergen_slug: str,
        ingredients_text: str | None,
        off_allergen_tags: list[str] | None = None,
        off_trace_tags: list[str] | None = None,
        ocr: bool = False,
        gaet: bool = True,
        spor: bool = True,
    ) -> AllergenVerdict:
        """
        Husket: svaret afhænger KUN af det, der står i kaldet, og af reglerne, som læses
        én gang ved opstart. Kalderen får sin egen kopi, for flere af dem retter i den.
        """
        v = self._husket(allergen_slug, ingredients_text, tuple(off_allergen_tags or ()),
                         tuple(off_trace_tags or ()), ocr, gaet, spor)
        return replace(v, hits=[replace(h) for h in v.hits])

    def _evaluate(
        self,
        allergen_slug: str,
        ingredients_text: str | None,
        off_allergen_tags: tuple[str, ...],
        off_trace_tags: tuple[str, ...],
        ocr: bool,
        gaet: bool,
        spor: bool,
    ) -> AllergenVerdict:
        """
        `spor=False`: familien har sagt, at spor af netop det her er i orden. Så er en
        sporsætning ingen grund. Alt andet gælder stadig, også en usikker ingrediens,
        som sporet ellers ville have stået foran.
        """
        rules = self.allergens[allergen_slug]
        off_tag = rules["meta"].get("off_tag")

        # 1. OFF's strukturerede allergen-tags vinder, når de findes.
        #    Kun gyldigt for EU-14; jordbær/banan har off_tag = null.
        if off_tag and off_tag in (off_allergen_tags or []):
            return AllergenVerdict(allergen_slug, State.CONTAINS, Basis.OFF_ALLERGEN_TAG)

        text = normalize(ingredients_text)
        if not text:
            return AllergenVerdict(allergen_slug, State.UNKNOWN, Basis.NO_TEXT)

        # 2. Maskér FØR match. Rækkefølgen er hele pointen.
        #    - contains ser hverken undtagelser eller maybe-mønstre.
        #      Uden det ville "jordbæraroma" blive rød på præfikset "jordbær".
        #    - maybe ser kun undtagelserne maskeret væk.
        #    - »fri for mælk« maskeres i begge (se _fri_for_spans).
        #    - i tekst fra et foto gælder undtagelser og maybe også i deres
        #      fejllæste stavemåder (LAEST): »malkesyre« er stadig mælkesyre.
        r = rules["laest"] if ocr else rules
        fri = self._fri_for_spans(text)
        for_contains = self._mask_spans(
            self._mask(text, r["exclude"] + r["maybe"], se_efter=rules["se_efter"]), fri
        )
        protect = [
            (h.start, h.end) for h in self._find(text, text, r["maybe"])
        ]
        for_maybe = self._mask_spans(
            self._mask(text, r["exclude"], protect=protect), fri
        )

        # Sporangivelsen maskeres UD af contains-passet. "Kan indeholde spor
        # af mælk" må ikke læses som mælk i ingredienslisten — det er hele
        # forskellen mellem "aldrig" og "vi vurderer fra gang til gang".
        # Står allergenet BÅDE i listen og i sporangivelsen, vinder listen,
        # fordi det kun er spanet der maskeres.
        spor_spans = self._spor_spans(text)
        for_contains = self._mask_spans(for_contains, spor_spans)
        # Er spor i orden, er det kun selve sporet, der er det. Står der andet i sætningen,
        # kan det være listen, der fortsætter: »olie (kan indeholde spor af soja), smør,
        # salt«. Før var varen gul alligevel; nu ville smørret være helt væk.
        spor_maerke, spor = spor, spor or not all(self._kun_spor(text[a:b]) for a, b in spor_spans)

        hits = self._find(for_contains, text, rules["contains"])
        if hits:
            return AllergenVerdict(allergen_slug, State.CONTAINS, Basis.TEXT_MATCH, hits)

        if spor_maerke and off_tag and off_tag in (off_trace_tags or []):
            return AllergenVerdict(allergen_slug, State.TRACE_RISK, Basis.OFF_TRACE_TAG)

        # Kommer teksten fra OCR, prøver vi også omtrentlige match, før vi
        # nøjes med "fandt ingenting". Se FOLD-kommentaren øverst.
        if ocr:
            # Først de målte fejllæsninger, præcist og med samme ordgrænse
            # som ellers. Citatet er hele ordet, som det blev læst.
            fz = [
                (h.pattern, h.start, slut, text[h.start:slut])
                for h in self._find(for_contains, text, r["contains"])
                for slut in [ORDREST.match(text, h.end).end()]
            ]
            # `gaet=False` nøjes med dem: hele pakketeksten (adresser,
            # næringstabel, datomærkning) tåler ikke, at der gættes frit.
            if not fz and gaet:
                fz = _fuzzy_spans(for_contains, rules["gaet"], self.kendte_ord)
            if fz:
                return AllergenVerdict(
                    allergen_slug,
                    State.CONTAINS,
                    Basis.OCR_FUZZY,
                    [Hit(pattern=p, start=a, end=b, excerpt=raw) for p, a, b, raw in fz],
                )

        # Nævner sporangivelsen NETOP dette allergen? Så er det gult — og
        # kun for det allergen. Før gjorde enhver sporadvarsel alle 17
        # gule, også dem etiketten slet ikke nævner, og en app der råber
        # ulv ved hver vare bliver holdt op med at blive læst.
        if spor and spor_spans:
            spor_hits: list[Hit] = []
            vagt = False
            # En sporsætning på svensk, norsk eller tysk er aldrig vag: den
            # nævner et allergen, vi blot ikke har navnet på ("nötter").
            naboer = set(self._spor_spans(text, self.spor_naboer))
            for a, b in spor_spans:
                udsnit = text[a:b]
                for h in self._find(udsnit, udsnit, r["contains"]):
                    spor_hits.append(Hit(h.pattern, a + h.start, a + h.end, h.excerpt))
                if (a, b) not in naboer and not self._naevner_allergen(udsnit):
                    vagt = True
            if spor_hits:
                return AllergenVerdict(
                    allergen_slug, State.TRACE_RISK, Basis.TRACE_STATEMENT, spor_hits
                )
            if vagt and spor_maerke:
                return AllergenVerdict(
                    allergen_slug,
                    State.TRACE_RISK,
                    Basis.TRACE_UNSPECIFIED,
                    [Hit(t, a, b, text[a:b]) for a, b in spor_spans for t in ["spor"]][:1],
                )

        maybe_hits = self._find(for_maybe, text, r["maybe"])
        if maybe_hits:
            return AllergenVerdict(
                allergen_slug, State.TRACE_RISK, Basis.TEXT_MAYBE, maybe_hits
            )

        # 3. Intet fundet. Det er UNKNOWN — ikke FREE.
        fremmed = len(set(FREMMED.findall(text))) >= 2 and not LAESBART.search(text)
        return AllergenVerdict(allergen_slug, State.UNKNOWN, Basis.FREMMED_SPROG if fremmed else Basis.NOT_FOUND_IN_TEXT)

    def _kun_spor(self, saetning: str) -> bool:
        """Husket: hvert allergen spørger om den samme sætning."""
        if saetning not in self._kun_spor_cache:
            if len(self._kun_spor_cache) > 1024:
                self._kun_spor_cache.clear()
            self._kun_spor_cache[saetning] = self._se_om_kun_spor(saetning)
        return self._kun_spor_cache.get(saetning, False)

    def _se_om_kun_spor(self, saetning: str) -> bool:
        """
        Er der KUN et spor i sporsætningen: allergener med komma eller bindeord imellem?

        En parentes, der lukker noget fra før sætningen, slutter den. Det gør to navne
        lige efter hinanden også: »spor af mælk Hvedemel, …« er listen, der begynder. Og et
        kolon efter et navn, og navne, der er løbet sammen (»nødder+smør+salt«).
        """
        rest = saetning[max((m.end() for _, rx in self.trace_markers for m in [rx.match(saetning)] if m), default=0):]
        for luk, aabn in ((")", "("), ("]", "[")):
            dybde = 0
            for n, c in enumerate(rest):
                dybde += (c == aabn) - (c == luk)
                if dybde < 0:
                    if re.search(r"\w", rest[n:]):
                        return False
                    break
        navn_foer = navn_set = False
        for led in re.finditer(r"[^\s,()\[\]:/]+|[,()\[\]:/]", rest):
            o = led.group(0)
            if (o == ":" and navn_set) or re.search(r"[+·|{}]", o) or len(re.findall(r"[-–—‑−]", o)) > 1:
                return False
            if o in ",()[]:/" or o in SPOR_BINDEORD:
                navn_foer = False
            elif navn_foer or not any(rx.match(o) for r in self.allergens.values()
                                      for k in ("contains", "maybe") for _, rx in r["laest"][k]):
                return False
            else:
                navn_foer = navn_set = True
        return True

    def ligner(self, slug: str, navn: str | None) -> bool:
        return self._ligner_husket(slug, navn)

    def _ligner(self, slug: str, navn: str | None) -> bool:
        """Et NAVN, der ligner eller ender på noget på listen (»Babybanan«). Kun til navne:
        i en ingrediensliste gav det for mange falske."""
        t, r = normalize(navn), self.allergens[slug]
        for _, rx in r["exclude"]:
            t = rx.sub(" ", t)
        # »Bannaner«, »Ba-nan«: dobbelte bogstaver og skilletegn tæller ikke.
        def kort(x: str) -> str:
            return re.sub(r"(.)\1+", r"\1", re.sub(r"[\W_]", "", fold(x)))
        return self.evaluate(slug, t, ocr=True).state != State.UNKNOWN or any(
            len(o) >= 5 and kort(o.lower()) in kort(t)
            for o in (r["meta"].get("contains") or []) + (r["meta"].get("andre_sprog") or []))

    def naevner_spor(self, allergen_slug: str, text: str | None) -> bool:
        """Står netop det her allergen i en sporsætning? Også når det OGSÅ står i
        listen: evaluate() svarer kun med det værste. Med fotoets stavemåder, for den
        gemte tekst er tit læst af et billede (»spor af malk«)."""
        text = normalize(text)
        return any(self._find(text[a:b], text[a:b], self.allergens[allergen_slug]["laest"]["contains"])
                   for a, b in self._spor_spans(text))

    def skal_ses_efter(
        self, allergen_slug: str, ingredients_text: str | None, ocr: bool = False
    ) -> Hit | None:
        """
        Det første ord, familien har besluttet, at et menneske skal se efter
        (`se_efter`: »yoghurtkultur«, »vegansk mayonnaise«).

        For sig, fordi evaluate() kun svarer med ÉN grund: en unavngiven
        sporsætning ville skjule, at ordet også står der.
        """
        rules = self.allergens[allergen_slug]
        r = rules["laest"] if ocr else rules
        text = normalize(ingredients_text)
        maskeret = self._mask_spans(
            self._mask(text, r["exclude"]), self._fri_for_spans(text))
        moenstre = [(p, rx) for p, rx in r["maybe"] if p in rules["se_efter"]]
        return next(iter(self._find(maskeret, text, moenstre)), None)

    def evaluate_all(self, slugs: list[str], **kw) -> list[AllergenVerdict]:
        return [self.evaluate(s, **kw) for s in slugs]


def aggregate(verdicts: list[AllergenVerdict]) -> str:
    """
    Samlet dom for en scanning.
      unsafe    — mindst ét allergen er fundet
      caution   — spor/usikkerhed
      unverified— ingen blokeringer, men ikke alt er manuelt bekræftet
      safe      — alle valgte allergener manuelt sat til FREE
    """
    if any(v.state == State.CONTAINS for v in verdicts):
        return "unsafe"
    if any(v.state == State.TRACE_RISK for v in verdicts):
        return "caution"
    if verdicts and all(
        v.state == State.FREE and v.basis in (Basis.MANUAL, Basis.FLERTAL) for v in verdicts      # kun menneskers svar
    ):
        return "safe"
    return "unverified"
