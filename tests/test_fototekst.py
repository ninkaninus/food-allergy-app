"""
Tekst fra et foto er ikke stavet som på pakken (0.30.0).

Målt på 332 rigtige fotos: »næringsindhold« stod 121 gange rigtigt, 70 gange
som »naeringsindhold«, 21 som »naringsindhold«, 17 som »neringsindhold« og 14
som »næeringsindhold«. De samme fejl rammer »mælk« og »æg«. Og de samme
fotos gav 13 falske mælk på 269 varer uden mælk — mest ord, der var læst helt
rigtigt, eller som kun manglede en prik.

Alle tekster her er opdigtede; ordene er dem, der stod på pakkerne.
"""
import pathlib
import re

import pytest
import yaml

from app.matcher import Basis, Ruleset, State
from app.ocr import clean

ROD = pathlib.Path(__file__).resolve().parents[1]
R = Ruleset(ROD / "data" / "allergens.yaml")
YAML = yaml.safe_load((ROD / "data" / "allergens.yaml").read_text(encoding="utf-8"))
PROEVES = ("maelkeprotein", "aeg", "sesam", "fisk", "jordbaer", "banan", "kiwi", "tomat")


def dom(slug, tekst, ocr=True):
    return R.evaluate(slug, tekst, ocr=ocr)


# --- ae/oe/aa er samme ord, også uden foto ---------------------------------

@pytest.mark.parametrize("slug,tekst", [
    ("maelkeprotein", "Hvedemel, maelk, salt"),
    ("maelkeprotein", "Hvedemel, floedepulver, salt"),
    ("aeg", "LASAGNEPLADER MED AEG"),
    ("jordbaer", "socker/sukker,jordgubb/jordbaer"),
])
def test_ae_oe_aa_er_samme_ord(slug, tekst):
    v = dom(slug, tekst, ocr=False)
    assert (v.state, v.basis) == (State.CONTAINS, Basis.TEXT_MATCH)


@pytest.mark.parametrize("tekst", [
    "IKKE TILSAT OLIE MAELKEFRI ZONE IKKE TILSAT SUKKER",
    "Sukker, aegte vanilje, kakaosmoer",
])
def test_undtagelser_gaelder_ogsaa_stavet_med_ae(tekst):
    for slug in PROEVES:
        assert dom(slug, tekst).state == State.UNKNOWN, slug


# --- de målte fejllæsninger, også inde i en sammensætning ------------------

@pytest.mark.parametrize("slug,laest", [
    # De første slap forbi gættet før 0.30.0; resten blev fanget og skal blive ved.
    ("maelkeprotein", "sodmalkspulver"), ("maelkeprotein", "malkechokolade"),
    ("maelkeprotein", "karnemalkspulver"), ("maelkeprotein", "s0dmelkspulver"),
    ("aeg", "pasteuriserede eg"), ("aeg", "skrabeag"), ("jordbaer", "jordbarpulver"),
    ("maelkeprotein", "malkepulver"), ("maelkeprotein", "skummetmalkspulver"),
    ("maelkeprotein", "sm0r"), ("maelkeprotein", "flodepulver"),
    ("aeg", "aggeblommepulver"), ("jordbaer", "jordberpuré"), ("jordbaer", "frysetørrede jordbar"),
])
def test_fejllaest_ae_oe_aa_fanges_i_fototekst(slug, laest):
    v = dom(slug, f"Hvedemel, vand, {laest} (4 %), salt.")
    assert (v.state, v.basis) == (State.CONTAINS, Basis.OCR_FUZZY)
    assert v.hits[0].excerpt in (laest, laest.split()[-1]), "citatet er ordet, som det blev læst"
    # Ren tekst er ikke læst af et foto: dér er »malkepulver« ikke mælk.
    assert dom(slug, f"Hvedemel, vand, {laest} (4 %), salt.", ocr=False).state != State.CONTAINS


@pytest.mark.parametrize("tekst", [
    "Vand, malkesyre (E270), salt",            # mælkesyre
    "Vand, melkesyre, salt",
    "Sukker, kakaosmor, kokosmalk",
    "Sukker, agte vanilje, egte lakrids",
    "100 % malkefri",
    "Rugmel, jordnoddesmor",
])
def test_undtagelser_gaelder_ogsaa_fejllaest(tekst):
    """Ellers ville de nye fejllæsninger gøre mælkesyre til mælk."""
    for slug in PROEVES:
        assert dom(slug, tekst).state == State.UNKNOWN, slug


def test_maybe_gaelder_ogsaa_fejllaest():
    assert dom("maelkeprotein", "Vand, malkesyrekultur").basis == Basis.TEXT_MAYBE
    assert dom("jordbaer", "Sukker, jordbararoma, citronsyre").basis == Basis.TEXT_MAYBE
    assert dom("maelkeprotein", "Kan indeholde spor af malk.").basis == Basis.TRACE_STATEMENT


def test_hvert_regelord_og_hver_fejllaesning_er_roed_i_fototekst():
    """
    Den farlige retning, prøvet på hele regelsættet: fototeksten har bredere
    undtagelser end ren tekst, og ingen af dem må skjule et ord fra contains.
    """
    fejl = {"æ": ["ae", "a", "e", "æe"], "ø": ["oe", "o", "0"], "å": ["aa", "a"],
            "ä": ["a"], "ö": ["o"], "ü": ["u"]}
    galt, n = [], 0
    for a in YAML["allergens"]:
        for p in (a.get("contains") or []) + (a.get("andre_sprog") or []):
            laest = [p] + [p[:i] + f + p[i + 1:] for i, c in enumerate(p)
                           if len(p) >= 4 for f in fejl.get(c, [])]
            for ord_ in laest:
                n += 1
                if dom(a["slug"], f"vand, {ord_}, salt").state != State.CONTAINS:
                    galt.append((a["slug"], p, ord_))
    assert n > 600 and not galt, galt


# --- »æg« er for kort til at gætte på — undtagen som et led i listen -------

@pytest.mark.parametrize("tekst", [
    "Hvedemel, sukker, eg, invertsukker",
    "Hvedemel, sukker, ag, invertsukker",
    "Hvedemel, sukker,eg,invertsukker",
    "Pasta (durumhvede, eg), salt",
    "Hvedemel, sukker, EG* (12 %), salt",
    "Hvedemel, skummetmælk, æeg, invertsukker",   # sådan stod det på en pakke
])
def test_fejllaest_aeg_som_led_i_listen(tekst):
    assert dom("aeg", tekst).state == State.CONTAINS


@pytest.mark.parametrize("tekst", [
    "Salt. DE NI 22293 EG EMBALLAGEN SORTERES SOM PLAST",   # sundhedsmærket
    "krydderier (løg, peber)*, EG dextrose*, rødbedepulver*",
    "Agurk, egnet til frysning, eget brug. Lidl Stiftung & Co. KG",
    "laag in vetten. INGREDIENTEN: water",
])
def test_eg_og_ag_er_ikke_aeg_uden_for_listen(tekst):
    assert dom("aeg", tekst).state == State.UNKNOWN


def test_ag_og_eg_er_kun_aeg_i_fototekst():
    assert dom("aeg", "Hvedemel, sukker, eg, invertsukker", ocr=False).state != State.CONTAINS


# --- harmløse ord, der kun mangler en prik ---------------------------------

@pytest.mark.parametrize("tekst", [
    "Grisekød, salt, logpulver, logekstrakt, peber.",
    "Grisekød, salt, lógpulver, allehånde.",
    "Rugmel og rugkerner fra Danmärk og solsikkekerner fra EU.",
    "Uåbnet: Se datomarkning. Opdrættet i Norge. Se datomærking.",
    "Sukkerroefibre, rapsolie, salt, psylliumfroskaller.",
    "Vetemjöl, vatten, blå vallmofrön 3%, vetegluten.",
    "VÄXTBASERAD HAVREDRYCK. UItrapastöriserad. Vatten, havre.",
    "Soya products fit in a varied, balanced diet. Varieret og balanceret kost.",
    "Økologisk muskatpulver, økologisk æblepulver, salt.",
    "Fremstillet i Tyskland, Bauernallee 9.",
])
def test_rigtigt_laeste_ord_og_tabte_prikker_er_ikke_allergener(tekst):
    for slug in PROEVES:
        assert dom(slug, tekst).state == State.UNKNOWN, slug


@pytest.mark.parametrize("slug,laest", [
    ("aeg", "|øgpulver"), ("aeg", "1øgpulver"), ("aeg", "agpulver"), ("aeg", "egpulver"),
    ("aeg", "æqgepulver"), ("aeg", "aeggepulver"),          # ikke æblepulver
    ("banan", "balanpuré"), ("banan", "bananflaqer"),        # ikke balance
    ("maelkeprotein", "vallepulwer"), ("maelkeprotein", "va1le"),   # ikke vallmofrön
    ("maelkeprotein", "datomærkning, maelk"), ("maelkeprotein", "Danmärk. Skummetmeelk"),
])
def test_de_nye_kendte_ord_skjuler_ingen_fejllaesning(slug, laest):
    assert dom(slug, f"Hvedemel, vand, {laest}, salt.").state == State.CONTAINS


# --- svensk, norsk og tysk --------------------------------------------------

@pytest.mark.parametrize("slug,tekst", [
    ("maelkeprotein", "Vetemjöl, socker, mjölk, salt"),
    ("maelkeprotein", "Vetemjöl, skummjölkspulver, grädde, smör"),
    ("maelkeprotein", "Hvetemel, sukker, helmelkpulver, fløte"),
    ("maelkeprotein", "Hvetemel, mysepulver (melk)"),
    ("maelkeprotein", "Zutaten: Weizenmehl, Magermilchpulver, Sahne"),
    ("maelkeprotein", "Zutaten: Zucker, Süßmolkenpulver, Käse, Joghurt"),
    ("aeg", "Vetemjöl, socker, ägg, salt"), ("aeg", "Vetemjöl, äggula, helägg"),
    ("aeg", "Hvetemel, helegg, salt"), ("aeg", "Zutaten: Hühnereiweißpulver, Eigelb"),
    ("aeg", "Zutaten: Weizenmehl, Eier, Volleipulver"),
    ("jordbaer", "Socker, jordgubbar 12 %, citronsyra"),
    ("jordbaer", "Zucker, Erdbeeren, Erdbeerpüree"),
])
def test_naboernes_ord_laeses(slug, tekst):
    v = dom(slug, tekst, ocr=False)
    assert (v.state, v.basis) == (State.CONTAINS, Basis.TEXT_MATCH)


def test_tabte_prikker_paa_svensk_laeses_i_fototekst():
    for slug, laest in (("maelkeprotein", "mjolk"), ("maelkeprotein", "skummjolkspulver"),
                        ("maelkeprotein", "gradde"), ("aeg", "aggula"), ("maelkeprotein", "mjólk")):
        assert dom(slug, f"Vetemjol, socker, {laest}, salt").state == State.CONTAINS, laest


@pytest.mark.parametrize("tekst", [
    "Lasagneplader af durumhvede. Opbevares i kassen. Kassler, salt.",   # ~sahne, ~käse, ~vassle
    "Eiweiß 12 g. Ein Produkt aus Deutschland.",                         # protein, ikke æg
    "Säuerungsmittel: Milchsäure. Milchreis (Rundkornreis).",
    "Perfekt på smörgåsen. Mjölkfri och melkefri. Milchfrei.",
    "Surhetsreglerande medel (mjölksyra), surhetsregulerende middel (melkesyre).",
])
def test_naboernes_ord_gaettes_aldrig_og_har_deres_undtagelser(tekst):
    for slug in PROEVES:
        assert dom(slug, tekst).state == State.UNKNOWN, slug


def test_andre_sprog_gaettes_ikke():
    for a in YAML["allergens"]:
        assert not set(a.get("andre_sprog") or []) & set(R.allergens[a["slug"]]["gaet"])


def test_jordgubbsarom_er_gul_som_jordbaeraroma():
    assert dom("jordbaer", "Socker, jordgubbsarom", ocr=False).basis == Basis.TEXT_MAYBE
    assert dom("jordbaer", "Zucker, Erdbeeraroma", ocr=False).basis == Basis.TEXT_MAYBE


@pytest.mark.parametrize("tekst", [
    "Råg, vatten, salt, jäst. Kan innehålla spår av mjölk och ägg.",
    "Rug, vann, salt, gjær. Kan inneholde spor av melk og egg.",
    "Roggen, Wasser, Salz. Kann Spuren von Milch und Eiern enthalten.",
])
def test_spor_paa_nabosprogene_er_spor(tekst):
    for slug in ("maelkeprotein", "aeg"):
        assert dom(slug, tekst, ocr=False).basis == Basis.TRACE_STATEMENT, slug
    assert dom("jordbaer", tekst, ocr=False).state == State.UNKNOWN


def test_spor_paa_nabosprogene_er_aldrig_vage():
    """»nötter« kan appen ikke navnet på — men det er ikke »andre allergener«."""
    for tekst in ("Kakao, socker. Kan innehålla spår av hasselnötter och mandlar.",
                  "Kakao, sukker. Kan inneholde spor av nøtter.",
                  "Kakao, Zucker. Kann Spuren von Nüssen und Senf enthalten."):
        for slug in PROEVES:
            assert dom(slug, tekst, ocr=False).state == State.UNKNOWN, (slug, tekst)
    # Den danske vage sætning er stadig vag.
    assert dom("maelkeprotein", "Kakao. Kan indeholde spor af andre kornsorter.", ocr=False).basis \
        == Basis.TRACE_UNSPECIFIED


# --- »fri for mælk« er ikke mælk --------------------------------------------

@pytest.mark.parametrize("tekst", [
    "Fri for mælk og gluten. Plantebaseret.",
    "Fri från/for mjölk/melk/mælk och/og gluten. Växtbaserad/Plantebaseret",
    "Frifran/for mjoölk/melk/malk och/og gluten.Växtbaserad",     # som den blev læst
    "Frifrán/formjolk/melk/malkoch/oggluten.Växtbaserad/Plantebaseret",
    "Free from milk and gluten. Frei von Milch.",
])
def test_fri_for_er_ikke_et_fund(tekst):
    for slug in ("maelkeprotein", "gluten"):
        assert dom(slug, tekst).state == State.UNKNOWN, slug


@pytest.mark.parametrize("tekst", [
    "Fri for gluten mælk, sukker, salt",            # punktummet før listen blev tabt
    "Fri for gluten, mælk, sukker, salt",           # ... eller læst som komma
    "Fri for farvestoffer og mælk",                 # stopper ved første ord, der ikke er et allergen
    "Kan ikke garanteres fri for mælk",
    "Produktet er ikke fri for mælk",
    "Vi kan ikke garantere, at produktet er helt fri for mælk",
    "Ingen garanti for, at varen er fri for mælk",
    "Fri for gluten. Ingredienser: vand, mælkeprotein",
    "Fri for mælk og æg. Kan indeholde spor af nødder. Sødmælkspulver.",
])
def test_fri_for_skjuler_ikke_maelk_i_listen(tekst):
    assert dom("maelkeprotein", tekst, ocr=False).state == State.CONTAINS


def test_ikke_i_en_anden_saetning_ophaever_ikke_fri_for():
    assert dom("maelkeprotein", "Indeholder ikke nødder. Fri for mælk.", ocr=False).state == State.UNKNOWN


# --- »ikke« foran en undtagelse ophæver den ---------------------------------

@pytest.mark.parametrize("slug,tekst", [
    ("gluten", "OBS: ikke glutenfri. Majsmel, salt."), ("gluten", "Not gluten-free."),
    ("maelkeprotein", "Ikke mælkefri"), ("aeg", "Kål, ikke-vegansk mayonnaise"),
])
def test_ikke_foran_en_undtagelse(slug, tekst):
    assert dom(slug, tekst, ocr=False).state == State.CONTAINS


def test_undtagelsen_gaelder_stadig_uden_ikke():
    assert dom("gluten", "Glutenfri. Majsmel, salt.", ocr=False).state == State.UNKNOWN
    assert dom("maelkeprotein", "Mælkefri margarine", ocr=False).state == State.UNKNOWN
    # Kun løfter ophæves. »nødvendig« er en undtagelse, fordi den ligner »nødde«.
    assert dom("noedder", "Omrøring er ikke nødvendig. Salt.").state == State.UNKNOWN


# --- varenavne, der ikke siger noget om indholdet --------------------------

@pytest.mark.parametrize("tekst", [
    "BUTTERDEJ 275 g vegetabilsk margarine (palmeolie, vand, rapsolie), hvedemel",
    "Smørbart plantefedtstof 75 %. Ingredienser: sheaolie, vand, kokosolie",
    "Bananfri mos: pærepuré 29 %, butternut græskar 16 %, butternut squash puré",
])
def test_butterdej_smoerbar_og_butternut_er_ikke_maelk(tekst):
    for ocr in (False, True):
        assert dom("maelkeprotein", tekst, ocr=ocr).state == State.UNKNOWN


@pytest.mark.parametrize("tekst", [
    "Butterdej (hvedemel, smør, vand, salt)",
    "Smørbar blanding: smør 62 %, rapsolie",
    "Butterdej, butter, nuts",
    "Ikke smørbar. Butterde] med smør",
    "Butternut, smørfedt",
])
def test_de_nye_undtagelser_skjuler_ikke_smoer(tekst):
    for ocr in (False, True):
        assert dom("maelkeprotein", tekst, ocr=ocr).state == State.CONTAINS


def test_flere_aeg_ord():
    for t in ("Hvedemel, skrabeæg, salt", "Hvedemel, frilandsæg", "Hvedemel, pasteuriserede æg",
              "Hvedemel, økologiske æg"):
        assert dom("aeg", t, ocr=False).state == State.CONTAINS, t


# --- orddeling i versaler og med svenske tegn -------------------------------

@pytest.mark.parametrize("tekst,slug", [
    (f"HVEDEMEL, {a}-\n{b}, SALT", s) for a, b, s in (
        ("FRISK", "OST", "maelkeprotein"), ("PIZZA", "OST", "maelkeprotein"), ("SMELTE", "OST", "maelkeprotein"),
        ("BLØD", "SMØR", "maelkeprotein"), ("ØKO", "ÆG", "aeg"), ("GLUTEN- MÆLK", "ÆG", "aeg"),
        ("GLUTEN- MÆLK", "ÆG", "maelkeprotein"), ("SKUMMET", "MÆLK", "maelkeprotein"))
] + [("hvedemel, frisk-\nost, salt", "maelkeprotein"), ("mel, øko-\næg", "aeg"), ("Friskost, salt", "maelkeprotein")])
def test_orddeling_skjuler_ikke_ost_og_aeg(tekst, slug):
    """»FRISKOST« har ingen ordgrænse foran osten, og så fandt reglen den ikke."""
    for ocr in (False, True):
        assert dom(slug, clean(tekst), ocr=ocr).state == State.CONTAINS


def test_orddeling_goer_aldrig_et_allergen_usynligt():
    """Hvert eneste allergennavn i reglerne, efter hver slags første halvdel. Står
    det rødt alene på linjen, skal det også stå rødt efter en bindestreg — medmindre
    det samlede ord er en undtagelse, vi selv har skrevet."""
    tabt = []
    for slug in PROEVES:
        for navn, _ in R.allergens[slug]["contains"]:
            if not navn.isalpha():
                continue
            for foerste in ("frugt", "soja", "gris", "kakao", "mandel", "ris", "bøffel"):
                # Sojamelk og mandelsmör er planter, også på svensk og norsk.
                if any(rx.match(foerste + navn) for _, rx in R.allergens[slug]["laest"]["exclude"]):
                    continue
                for t in (f"mel, {foerste}-\n{navn}, salt", f"mel, {foerste}-\n{navn}, salt".upper()):
                    alene = f"mel, {navn}, salt".upper() if t.isupper() else f"mel, {navn}, salt"
                    assert dom(slug, alene, ocr=False).state == State.CONTAINS, alene
                    if dom(slug, clean(t), ocr=False).state != State.CONTAINS:
                        tabt.append((slug, foerste, navn))
    assert not tabt, tabt[:20]


@pytest.mark.parametrize("fejl", [
    {"æ": "a"}, {"æ": "ae", "ø": "oe", "å": "aa"}, {"æ": "e", "ø": "o", "å": "a"}, {"ø": "0", "æ": "æe"}])
def test_orddeling_og_fejllaesning_paa_een_gang(fejl):
    """TØR-⏎MALK: både delt og læst skævt. Står det rødt alene på et foto, skal
    det også gøre det efter en bindestreg."""
    tabt = []
    for slug in PROEVES:
        for navn, _ in R.allergens[slug]["contains"]:
            laest = "".join(fejl.get(c, c) for c in navn)
            # »æg« læst som »ag« tæller kun som et helt led i listen, aldrig i et ord.
            if not navn.isalpha() or laest == navn or re.fullmatch("[aæe]+g", navn):
                continue
            for foerste in ("frugt", "tør", "gris"):
                for stor in (False, True):
                    alene, delt = f"mel, {laest}, salt", f"mel, {foerste}-\n{laest}, salt"
                    if stor:
                        alene, delt = alene.upper(), delt.upper()
                    if dom(slug, clean(alene)).state == State.CONTAINS != dom(slug, clean(delt)).state:
                        tabt.append((slug, foerste, laest))
    assert not tabt, (len(tabt), tabt[:20])


def test_clean_er_hurtig_paa_lange_raekker():
    import time

    start = time.perf_counter()
    clean("a" * 20000 + "- b " + "MEL, SALT-\nVAND " * 400)
    assert time.perf_counter() - start < 1


def test_orddeling_efter_en_plante_er_stadig_harmloes():
    for t in ("KAKAO-\nSMØR", "Kokos-\nmælk", "kokos-\nmælk", "KOKOS-\nMÆLK", "mandel-\nsmør"):
        assert dom("maelkeprotein", clean(f"SUKKER, {t}, SALT")).state == State.UNKNOWN, t


@pytest.mark.parametrize("tekst", [
    "fri for\nmælk (5%), sukker", "Fri for gluten og\nmælk, sukker, kakaosmør", "Fri for\nmælk, sukker, salt",
    "Kan ikke garanteres 100 pct. fri for mælk", "Hverken fri for mælk eller æg.",
    "lkke fri for mælk", "Vi kan desværre ikke på nogen måde love jer, at denne vare fra vores fabrik i Jylland "
    "er helt og aldeles fri for mælk",
])
def test_fri_for_skjuler_ikke_maelk_i_tvivlstilfaelde(tekst):
    assert dom("maelkeprotein", clean(tekst)).state == State.CONTAINS


def test_fri_for_gaelder_stadig_et_rent_loefte():
    for t in ("Fri for mælk og gluten.", "Fri från/for mjölk/melk/mælk och/og gluten. Vand, soja"):
        assert dom("maelkeprotein", clean(t)).state == State.UNKNOWN, t


def test_nabosprogs_spor_sluger_ikke_den_danske_liste():
    liste = "Hvedemel, sukker, smør, æg"
    assert dom("maelkeprotein", "Kan innehålla spår av nötter Hvedemel, sukker, vand, salt, gær, rapsolie, "
               "emulgator, hvedegluten, smør, æg").state == State.CONTAINS, "ordet blev skåret midt over"
    assert dom("maelkeprotein", f"Kan inneholde spor av nøtter DK {liste}").state == State.CONTAINS
    fyld = "Hvedemel, sukker, rapsolie, salt, emulgatorer, gær, farvestof, stivelse, vand, smør, æg"
    for t in (f"Kan inneholde spor av nøtter DK: {liste}", f"Kan innehålla spår av nötter (DK) {liste}",
              f"Kan inneholde spor av nøtter {fyld}"):
        for s in ("maelkeprotein", "aeg"):
            assert dom(s, t).state == State.CONTAINS, t
    assert dom("maelkeprotein", "Kan inneholde spor av melk og egg.").state == State.TRACE_RISK


def test_uden_maelk_paa_nabosprog():
    for t in ("Uten melk", "Utan mjölk", "Ohne Milch", "kokos-melk", "kakaosmör"):
        assert dom("maelkeprotein", t).state == State.UNKNOWN, t


def test_orddeling_samles_ogsaa_i_versaler():
    assert "JORDBÆR" in clean("SUKKER, JORD-\nBÆR (12 %), VAND")
    assert "MJÖLK" in clean("SOCKER, MJ-\nÖLK") and "mjölk" in clean("socker, mjö-\nlk")
    assert dom("jordbaer", clean("SUKKER, JORD-\nBÆR (12 %), VAND")).state == State.CONTAINS
    # Ikke på tværs af store og små: det er to ord.
    assert "Gluten- Og" in clean("Gluten- Og laktosefri")


# --- motoren gør stadig aldrig noget grønt ----------------------------------

def test_ingen_af_de_nye_veje_giver_groen():
    for tekst in ("Fri for mælk og æg.", "Mælkefri. Vegansk.", "mel, eg, salt", "malkepulver",
                  "Fri från/for mjölk/melk/mælk och/og gluten."):
        for slug in R.allergens:
            for ocr in (False, True):
                assert R.evaluate(slug, tekst, ocr=ocr).state is not State.FREE
                assert R.evaluate(slug, tekst, ocr=True, gaet=False).state is not State.FREE
