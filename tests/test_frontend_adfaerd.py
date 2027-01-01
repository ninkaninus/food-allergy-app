"""
Frontendens vagter, efterprøvet ved at KØRE dem — ikke ved at læse dem.

`tests/test_frontend.py` er statisk kontrol af kildeteksten, og den siger
det selv: den beviser, at kilden har den ønskede FORM, ikke at browseren
gør det rigtige. Vagterne omkring »hvad skal appen tjekke for« afgør,
hvilket allergensæt en dom bliver regnet ud fra, og en vagt, der står ét
trin for sent i en betinget kæde, består en substring-test og fejler i
Netto.

Derfor kører testene her `app/static/index.html`s modul i node med en
DOM-stub (`tests/frontend_stub.mjs`) og påstår om ADFÆRD: hvilke URL'er
blev kaldt, med hvilket sæt, og hvad står der på skærmen bagefter.

Alle ni scener er efterprøvet mod 0.23.1's index.html: hver eneste
FEJLER dér og består her. De beskriver altså en rettelse, ikke bare en
tilstand.

Node medfølger ikke repoet. Er den her ikke, springes testene over — og
en oversprunget test er ikke en grøn test. GitHubs ubuntu-kørere har node
forinstalleret, så CI kører dem.
"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

ROD = pathlib.Path(__file__).resolve().parents[1]
SIDE = ROD / "app" / "static" / "index.html"
STUB = pathlib.Path(__file__).resolve().parent / "frontend_stub.mjs"

node = shutil.which("node")
kraever_node = pytest.mark.skipif(node is None, reason="node er ikke installeret")

# Modulets funktioner er modul-scopede og ellers utilgængelige udefra.
# Linjen her er testens eneste indgreb i kildeteksten — getters, fordi
# let-bindingerne ændrer sig undervejs.
UDSTIL = """

globalThis.__t = {
  opdaterSelv, optagetAf, tjekVersion, get nyVersion(){ return nyVersion; }, set nyVersion(v){ nyVersion = v; }, set versionKl(v){ versionKl = v; }, SIDE_VERSION,
  lookup, tilfoejLoes, enigeOmKoden, forslagTil, vaagnOp, tekstRettet, soeg, hentKoe, paintWho, paintPrefChips, refreshAuth, malVaelgPanel,
  effektivAllergener, harValgtAllergener, prefs, hentKopi, soegState,
  VAELG_FOERST, KLAR_TIL_OPSLAG, HENTER_SAET, SPOERGSMAALET,
  get USER(){ return USER; },
  get ALLERGENS(){ return ALLERGENS; },
  get SERVER_ALLERGENS(){ return SERVER_ALLERGENS; },
  get AUTH_AFKLARET(){ return AUTH_AFKLARET; },
};
"""

# Scenerne bor i frontend_stub.mjs. Teksten her er den, en fejlbesked
# skal kunne læses med — hvad der går galt for et menneske, hvis scenen
# falder.
SCENER = {
    "halvt_svar": "et halvt svar går tabt, eller kommer igen, selv om varen er en anden end dengang",
    "halvt_svar_foer_billedet_er_laest": "et halvt svar udfylder alt, og billedet bliver aldrig læst",
    "halvt_svar_og_billedet": "et halvt »fri« skjuler det, billedet nævner",
    "halvt_svar_skrevet": "en liste skrevet med hånden er væk, når appen har været lukket",
    "soeg_i_butik": "en vare mangler på listen for en butik, og det siges ikke hvorfor",
    "butik_paa_varen": "en vare, der åbnes derhjemme, får den butik, hun stod i sidst",
    "mappe_paa_papir": "mappen har noget med, barnet ikke må få, eller en vare bliver væk mellem to ark",
    "en_linje_mangler": "en linje, appen ikke kunne læse, er væk uden et ord, og der foreslås »fri«",
    "slet_foer_og_efter": "ét tryk sletter hele listen, eller det slettede kan ikke hentes igen",
    "b1_logud": "en grøn SIKKER bliver stående, efter hun logger ud og sættet bliver tomt",
    "b1_chip": "en dom fra det gamle sæt bliver stående, når et allergen slås til",
    "b2_gammel_noegle": "det gamle localStorage-sæt (alle 17) gælder stadig, så appen aldrig spørger",
    "b3_besked_tages_ned": "»Vælg først …« bliver stående, efter hun har valgt",
    "b4_porten": "en scanning i AUTH-vinduet kasseres lydløst",
    "liste_naar_sessionen_udloeber": "listen bliver stående med domme fra det gamle sæt",
    "skjul_varer_med": "fravalget virker ikke sammen med søgningen, eller siger ikke, hvad det ikke ved",
    "find_sikker_vare": "søgningen viser andet end sikre varer, eller et svar for et andet sæt eller ord",
    "soegesvar_overhaler_hinanden": "et »Sikker« står under et andet ord eller et andet sæt, end det gælder",
    "soeg_bidragyder": "listen lover en bidragyder et valg, hun ikke må træffe",
    "ingen_allergenliste": "et fejlet /api/allergens låser appen uden at sige noget",
    "profiler_401": "en 401 fra /api/profiles ligner »ingen allergener slået til«",
    "koe_listen": "»Mangler svar« deler forkert, viser en dom eller fjerner på ét tryk",
    "koe_naeste_og_navne": "»Næste« åbner den forkerte vare, arver et svar eller gemmer et navn, ingen har valgt",
    "koe_naeste_under_pres": "turen kommer tilbage til det oversprungne, eller en fejl lander på den forkerte vare",
    "forside_og_navnebud": "en vare svares fri uden en forside, eller et gættet navn gemmer sig selv",
    "hylder": "hylderne skjuler varer uden at sige det",
    "stregkoden_ses_to_gange": "ét skævt billede opretter en vare, der ikke findes, eller viser en andens dom",
    "gemt_billede_af_forsiden": "en forside bliver læst som en ingrediensliste, eller omvendt",
    "log_ud_alle_steder": "man tror, at en tabt telefon er lukket ude, og det er den ikke",
    "koe_fjernede_siges": "listen skjuler varer uden at sige det",
    "forslag_efter_laesning": "et forslag bliver gemt som et svar, eller »fri« foreslås om noget, der er nævnt",
    "det_naevnte_foreslaas_aldrig_som_fri": "ét tryk gør noget fri, som billedet, teksten eller opslaget nævner",
    "besked_fornyes": "en død tilmelding bliver ikke fornyet, eller en levende bliver slået fra ved et udfald",
    "besked_paa_telefonen": "telefonen siger »slået til«, uden at serveren kan sende, eller får besked efter log ud",
    "vaelg_sin_egen_kode": "med en midlertidig adgangskode kan man ikke komme videre, eller man kan for meget",
    "rettigheder": "et fejltryk gør nogen til administrator, eller menuen viser en rettighed, der ikke gælder",
    "aendret_rolle_og_saet": "en grøn dom overlever, at rolle og allergener blev ændret på én gang",
    "login_med_andet_saet": "en grøn dom for færre allergener bliver stående, når familien logger ind",
    "aendret_rolle": "en åben app viser knapper, man ikke må bruge, eller mangler dem, man må",
    "uden_stregkode": "en frugt behandles som en pakke, eller »Mango« rettet til »Banan« bliver grøn",
    "billedet_venter": "et billede uden signal går tabt, sendes i en andens navn eller sendes to gange",
    "forael_uden_signal": "uden signal ventes der på en læsning, eller resten kan svares fri",
    "hjaelper_svar": "dagplejeren får ikke at vide, hvad der blev læst, eller tror, at varen er i orden",
    "farven_efter_gem": "det siges, at en vare er grøn, når den er rød",
    "frugt_paa_listen": "frugt og grønt står ikke på listen som andre varer, eller kan ikke svares som dem",
    "to_knapper": "en knap gør noget andet, end den siger, eller et svar er valgt på forhånd",
    "tekst_foldet": "teksten er foldet sammen, selv om appen er i tvivl om den",
    "hvor_langt": "man kan ikke se, hvor langt billedet er, eller at det er gået i stå",
    "ventende_mens_der_laeses": "et billede, der ventede, stopper læsningen af et nyere eller dækker over fundet",
    "proev_igen_i_panelet": "»Prøv igen« sender ikke billedet, eller det bliver ikke læst",
    "kopi_uden_signal": "et gammelt svar ligner et nyt, eller en ny vare kan ikke fotograferes uden signal",
    "kopi_foraeldet": "telefonen siger »Sikker« om en vare, den selv lige har set som rød",
    "kopi_fuld_telefon": "en gammel »Sikker« kommer tilbage, når telefonen er fuld",
    "nyt_billede_laaser": "»fri« kan gemmes, mens et nyt billede, der nævner allergenet, ikke er læst",
    "signal_foer_billedet": "en vare, der er scannet uden signal, bliver aldrig slået op",
    "to_billeder_i_traek": "»fri« kan gemmes, mens et af to billeder, der nævner allergenet, ikke er læst",
    "ulaest_med_gammelt_fund": "et ulæseligt billede skjuler det, et ældre billede nævner",
    "andre_billeder_undervejs": "»Resten er fri« kan bruges, mens et andet billede af varen ikke er set efter",
    "laesning_der_fejler": "»Resten er fri« kan bruges, selv om ingen har set, hvad varens andre billeder nævner",
    "selvopdatering": "en åben app bliver ved den gamle version, genindlæser i ring eller sletter det, hun er i gang med",
    "flertal": "uden login ser man en grøn, uden at det siges, at nogen er uenige",
    "telefonlogin": "adgangskoden alene lukker ind, et fortrudt fingeraftryk låser siden, eller et login slås fra ved ét tryk",
    "andres_svar": "en anden families svar er valgt på forhånd, eller deres »indeholder« bliver ikke sagt",
    "opret_familier": "en familie oprettes eller slettes ved et uheld, eller hjælperen får et barn, hun ikke har sagt ja til",
    "to_familier": "to børn fra hver sin familie forveksles, eller en uenighed går til den forkerte familie",
    "ny_allergi": "varer bliver svaret fri for noget nyt, uden at nogen har set listen, eller et fravalg går tabt",
    "personer": "et stort grønt »Sikker« for det ene barn står over et rødt for det andet, eller der svares for de forkerte",
    "intro": "dagplejeren får ikke at vide, at alt andet end grøn er et nej, eller det spærrer for appen",
    "i_stedet": "en vare foreslås som sikker for et andet sæt eller en anden vare, eller forslag vises på en grøn",
    "historik": "historikken viser en anden vares svar, eller et navn kan køre kode på siden",
    "install_pop": "anbefalingen om at installere kommer igen efter et nej, uden login eller oven i en vare",
    "gentjek_kun_det_sete": "et gentjek bliver lukket, uden at nogen har læst det, eller teksten forsvinder, mens hun skriver",
    "gentjek": "en uenighed bliver ikke sagt, ændrer et svar eller bliver lukket uden at nogen har set den",
    "koe_sortering": "listen er ikke sorteret som valgt, eller »næste« følger den ikke",
    "koe_daarlige_billeder": "et billede, ingen kan læse, ligger blandt dem, der kan svares på",
    "tilbage_fra_et_billede": "tilbage fra et stort billede går forbi varen, man er ved at svare på",
    "sloeret_billede": "et billede, ingen kan læse, sendes uden at det siges, eller et godt bliver stoppet",
    "kopi_hentes_sjaeldent": "hele listen hentes igen ved hvert opslag",
    "venter_i_lageret": "et billede uden signal ligger ikke i telefonens lager",
    "liste_uden_signal": "et gammelt »Sikker« i listen ligner et nyt, eller et filter virker ikke uden at sige det",
    "fejl_er_ikke_logget_ud": "en fejl på serveren sletter kopien og logger ud",
    "kopi_ved_opstart": "kopien gælder for en anden, for færre allergier, eller der kan svares uden net",
    "direkte_til_naeste": "et tryk til den forrige vare svarer på den næste, eller ingredienserne kan ikke ses",
    "fortryd_et_svar": "et grønt svar, der er trykket væk og gemt, bliver stående som grønt",
    "stop_med_at_tjekke": "ét fejltryk holder op med at tjekke for mælk på alle telefoner",
    "spor_valg": "et valg om spor vises, som serveren ikke har, eller en rød vare siger »indeholder« om et spor",
    "ny_adgangskode": "den forkerte bruger får en ny kode, eller den nye kan ikke læses og gives videre",
    "koe_fejl": "en fejl ligner »alt er klaret«",
    "koe_logud": "familiens liste bliver stående på en delt telefon efter logout",
    "koe_bidragyder": "en bidragyder ser en fane, serveren afviser hende på",
    "foto_paa_rette_vare": "billede eller tekst fra én vare havner på en anden, som så bekræftes",
    "foto_sendes_een_gang": "samme billede sendes to gange over dårligt signal",
    "ukendt_vare_bekraeftes": "en ukendt vare siges at være afgjort, eller et tabt gem er tavst",
    "gemt_foto_laeses": "en læsning skriver over det, et menneske har valgt",
    "samleknap_springer_billedets_spor_over": "»de uden advarsel er fri« tager spor med, som billedet nævnte",
    "ny_allergi_midt_i_listen": "panelet åbner ikke fra »Mangler svar«, eller opslaget kører i ring",
    "samme_billede_spoerger_ikke_igen": "et svar, der er nyere end billedet, står, når billedet læses igen",
    "to_vante_tryk_goer_ikke_maelk_groen": "to vante tryk gør en vare med mælk grøn",
    "intet_svar_ved_start": "»Du er logget ud«, når serveren bare ikke svarede",
    "dobbelttryk_paa_fri": "et dobbelttryk på »fri« gemmer varen som grøn",
    "scan_ny_efter_foto": "»Scan ny vare« kaster det indtastede væk",
    "b1_vaagn_op": "en grøn dom overlever, at familien slår et allergen til",
    "udloebet_login": "en udløbet session ligner en nulstillet app",
    "intet_svar": "»Prøv igen« uden noget at trykke på, eller et fund tabt i støj",
    "ny_eller_findes": "man kan ikke se, om varen allerede er tilføjet",
    "slet_vare": "en vare slettes ved et uheld, eller den forkerte slettes",
    "naeste_skridt": "»Bekræft« er fremhævet på en vare, appen intet ved om",
    "headeren": "headeren skriver ikke-dansk eller en rå slug",
}


@pytest.fixture(scope="module")
def modul(tmp_path_factory) -> str:
    """Modulet, som det udgives — trukket ud af den ene HTML-fil."""
    html = SIDE.read_text(encoding="utf-8")
    m = re.search(r'<script type="module">\n(.*?)\n</script>', html, re.S)
    assert m, "kunne ikke finde <script type=\"module\"> i index.html"
    sti = tmp_path_factory.mktemp("frontend") / "modul.mjs"
    sti.write_text(m.group(1) + UDSTIL, encoding="utf-8")
    return sti.as_uri()


@kraever_node
def test_modulet_er_syntaktisk_gyldigt(modul):
    """
    Det eneste syntakstjek, frontend har. Uden det opdages en manglende
    parentes i index.html først, når appen er tom i en browser.
    """
    r = subprocess.run([node, "--check", pathlib.Path(modul[len("file://"):])],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@kraever_node
@pytest.mark.parametrize("scene", list(SCENER), ids=list(SCENER))
def test_vagt(modul, scene):
    r = subprocess.run([node, str(STUB), modul, scene],
                       capture_output=True, text=True, timeout=60)
    assert r.stdout.strip(), f"stubben skrev intet.\n{r.stderr}"
    ud = json.loads(r.stdout.strip().splitlines()[-1])
    assert "fejl" not in ud, f"{SCENER[scene]}:\n{ud['fejl']}"
    faldne = [p for p in ud["paastande"] if not p["ok"]]
    assert not faldne, "{}:\n{}".format(
        SCENER[scene],
        "\n".join(f"  - {p['navn']} (fik: {p['detalje'] or '—'})" for p in faldne),
    )
    assert ud["paastande"], "scenen påstod ingenting"


TEKSTER = [
    "Hvedemel, vand, rapsolie, kokosmælk*,  vand,\nsalt, skummetmælkspulver\t(3 %), farve (E120), mælk.",
    "Pålæg med 80 % svinekød,\u00a0\u00a0vand, salt, æg", "  _Mælk_, SMØR®, *æg*\n\n• jordbær  ", "Kan indeholde spor af ÆG og Mælk", "Kokosmælk og ost", "",
]


@pytest.mark.skipif(shutil.which("node") is None, reason="node mangler")
def test_stregen_staar_under_praecis_det_motoren_fandt():
    """»kokosmælk« blev streget under som mælk, og den rigtige mælk til sidst gjorde ikke. Så
    ligner det en fejl i appen, og så trykker man »Fri« (0.52.0)."""
    from app.db import RULES
    from app.matcher import normalize
    html = SIDE.read_text(encoding="utf-8")
    kode = html[(i := html.index("function rensSom(t){")):html.index("\n}\n", i) + 2]
    ud = json.loads(subprocess.run(["node", "-e", kode + "console.log(JSON.stringify(JSON.parse(process.argv[1]).map(rensSom)))", json.dumps(TEKSTER)],
                                   capture_output=True, text=True, check=True).stdout)
    streger = {}
    for t, r in zip(TEKSTER, ud):
        assert r["ren"].rstrip() == normalize(t), "siden renser ikke teksten som motoren"
        for slug in RULES.allergens:
            for h in RULES.evaluate(slug, t).hits:
                vist = t[r["plads"][h.start]:r["plads"][h.end - 1] + 1]
                assert normalize(vist) == normalize(t)[h.start:h.end].strip() and r["ren"][h.start:h.end] in h.excerpt.lower()
                streger.setdefault((t[:9], slug), []).append(r["plads"][h.start])
    foerste = TEKSTER[0]
    maelk = streger[(foerste[:9], "maelkeprotein")]
    assert foerste.rindex("mælk") in maelk and foerste.index("kokosmælk") + 5 not in maelk
