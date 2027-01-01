---
name: ocr-deklarationer
description: Hvordan AllergiScan læser en varedeklaration af et foto — de to motorer, spaltelæsningen, redningsforsøgene, efterbehandlingen og de målte tal. Slå op før enhver ændring i ocr_service/, app/ocr.py, app/ocr_klient.py eller fotoruterne.
---

# OCR af varedeklarationer

Efterprøvet mod koden 21. august 2026 (efter 0.19.0). **Ændrer du
pipelinen, ændrer du denne fil i samme commit.**

## Hvorfor OCR er hovedvejen, ikke en nødløsning

Open Food Facts kender kun omkring **10 %** af familiens varer *med*
ingrediensliste. For resten er et foto af deklarationen den eneste vej til
et svar. Alt, hvad der gør fotovejen tungere eller mere upålidelig, rammer
9 ud af 10 varer — ikke kanten.

Det er også grunden til, at OCR-kvalitet er en sikkerhedssag og ikke en
finpudsning: taber læsningen ordet »skummetmælkspulver«, siger appen »Ved
det ikke« om en vare med mælk i.

## Vejen fra tryk til tekst

```
#ocrBtn (index.html)
  -> POST .../foto, så .../foto/{slags}/{id}/laes  app/main.py  (0.28.0: hovedvejen)
  -> POST /api/ocr              app/main.py  (reserve; require_user, def — ikke async)
     -> laes_deklaration()      app/ocr_klient.py
        -> POST {OCR_URL}/ocr   ocr_service/main.py   <- hovedvejen
        -> read_declaration()   app/ocr.py            <- faldskærm
     -> efterbehandl()          app/ocr.py            <- BETYDNINGEN lægges på her
     -> RULES.evaluate(..., ocr=True) for alle 17     <- kun til "efterse dette"
     -> _uden_for(): HELE teksten, uden frit gæt      <- "nævnt andre steder på pakken"
  -> bekræftelsesskærmen, hvor et menneske retter teksten
```

**Motoren afgør aldrig noget her.** OCR-resultatet lander som redigerbar
tekst; dommen opstår først, når et menneske trykker »Gem dom«. Se
`allergen-regler`-skillen for invarianten.

## To containere med vilje

`ocr_service/` er en **dum tjeneste**: pixels ind, tegn ud. Den kender
intet til dansk orddannelse, allergener eller domme. Tre grunde, som står
i filens egen docstring:

1. `onnxruntime` er native kode — et segfault må ikke tage web-appen og
   databasen med.
2. Modellerne fylder ~800 MB; app-imaget skal blive ved med at være
   hurtigt at rulle ud.
3. OCR er CPU-tungt og kan begrænses for sig (`OCR_THREADS`, `OCR_CPUS`).

App og OCR-image ruller altid ud som ét par, tagget med samme commit-sha
(`deploy/autodeploy.sh` kræver begge, før den rører noget).

**Læg aldrig betydning i tjenesten.** Ingen allergener, ingen
sektionsudklipning, ingen dansk orddannelse. Sikkerhedslogikken bor ét sted.

## Hovedvejen: `ocr_service/main.py` (rapidocr / PP-OCRv6)

- `RapidOCR` indlæses **dovent** i `engine()` — containeren skal svare på
  `/healthz` med det samme. `/klar` siger, om modellerne er inde; første
  kald koster ~5 s ekstra.
- EXIF-rotation rettes (`ImageOps.exif_transpose`) — telefoner gemmer
  stående billeder liggende. Ligger PAKKEN på siden i billedet, drejes
  billedet opret, før tegnene læses — se `laes_opret()` nedenfor. Der er
  stadig ingen OSD som på Tesseract-vejen: retningen ses på detektorens
  bokse og linjeklassifikatorens svar.
- Nedskalering til `MAX_SIDE = 3200`. Loft på uploadet: 12 MB.
- Svaret er `text` (linjer adskilt af `\n`), `confidence` (0-100, middel af
  linjescores), `linjer`, `engine`, `sekunder` og `drejet` (0, 90, 180 eller
  270 grader med uret, pakken lå; kun til fejlsøgning, appen bruger det ikke).

### `i_spalter()` — det vigtigste i tjenesten

Etiketter har næsten altid flere spalter, og OCR'en returnerer bokse
sorteret efter position. Uden spaltelæsning flettes venstre og højre
spalte linje for linje:

```
«Ingredienser:»          venstre
«højst +5 °C.»           HØJRE, flettet ind
«93 % grisekød, salt,»   venstre
```

Efter den fletning kan appen hverken finde begyndelsen eller slutningen på
ingredienslisten. Algoritmen:

- Spalter findes som **huller i boksenes x-midtpunkter**, ikke ved et fast
  lodret snit — skævt fotograferede etiketter driver vandret ned ad
  billedet.
- Linjehøjden måles som **venstre kants længde**, ikke boksens højde: en
  hældende boks er målt 103 px for en linje på 89.
- Et hul tæller, hvis det er både `2.5 × median_linjehøjde` **og**
  `0.12 × etiketbredde`. Kun det første ville splitte ernæringstabellers
  etiket/værdi-par; kun det andet misser smalle etiketter.
- `side_om_side()` kræver mindst 40 % lodret overlap — ellers er det ét
  afsnit over et andet, og et lodret snit ville stumpe teksten.
- Højst tre spalter (`dybde >= 2`), mindst 3 linjer i hver.

Er der intet tydeligt hul, er det én spalte, og rækkefølgen står som den er.

### `laes_opret()` — pakken ligger på siden eller på hovedet

**53 af familiens 332 fotos — hvert sjette — er taget med pakken på siden.**
Alle ligger samme vej: en kvart omgang med uret, så linjerne læses nedad.
(Facit-noterne nævner 51 af dem; læseren finder de 51 og to til, som er
set efter.)

PP-OCR læser godt nok linjer på tværs (et højt, smalt udsnit lægges ned, og
linjeklassifikatoren vender det, der står på hovedet), og derfor så det
længe ud, som om der intet var at gøre. Men to ting gik galt:

- **Rækkefølgen.** Boksene står i billedets koordinater, og `i_spalter()`
  læser oppefra og ned. Lå pakken på siden, kom linjerne i tilfældig eller
  omvendt rækkefølge, ingredienslisten stod FØR »Ingredienser:«, og
  `extract_section()` klippede den væk. Sådan blev et jordbær overset.
- **Tegnene.** Detektoren finder linjer på tværs dårligere. Målt på 40
  oprette fotos, drejet som pixels: 85 % af ordene blev genfundet ved en
  kvart omgang, 68 % ved tre kvarte og 63 % på hovedet — mod 97 %, når
  samme billede blot gemmes igen som JPEG. Fundene for de 17 allergener
  skiftede på 6, 13 og 18 af de 40.

Derfor drejes BILLEDET opret, og der læses igen:

1. **`_find()`** kører detektoren og linjeklassifikatoren: RapidOCR's egne
   trin (`load_img`, `preprocess_img`, `run_ocr_steps` med `use_rec` slået
   fra — det samme som `RapidOCR.__call__` i 3.9.2). Resultatobjektet har
   ikke klassifikatorens svar, så de gribes her. **`_genkend()`** læser
   tegnene bagefter (`recognize_txt`, `build_final_output`) og sorterer
   klassifikatorens svar, så de passer til de linjer, der er tilbage.
2. **`retning()`** stemmer. Hver boks stemmer med sin længde på den vej,
   udsnittet blev læst. Afgørelsen falder i to trin, fordi de to
   oplysninger ikke er lige gode:
   - *Leddet* (vandret/lodret) ses på boksenes form. Mindst **70 %** af
     tekstlængden skal ligge på samme led (`ANDEL`); næsten kvadratiske
     bokse (under 2:1) stemmer ikke.
   - *Fortegnet* kommer fra klassifikatoren, og den er skæv: på en opret
     linje siger den »180« med score over 0,9 i 1,4 % af tilfældene, på en
     linje på hovedet langtfra altid. Derfor kræves intet flertal: er
     **30 %** af længden vendt (`VENDT`), står teksten på hovedet. Målt:
     højst 23 % på de 332 rigtige fotos, mindst 32 % på 80 syntetisk
     vendte.
   - Under 4 linjer (`MIN_LINJER`) afgøres ingenting.
3. Står teksten opret (eller er vi i tvivl), er læsningen færdig — præcis
   som før og på samme tid.
4. Er teksten drejet, drejes billedet (`Image.transpose`, tabsfrit), og
   linjerne findes igen. **Står teksten så ikke opret, tog den første
   afstemning fejl**, og billedet læses, som det kom — i tvivl skal en god
   læsning ikke vendes på hovedet. Det står i loggen. Er serveren så langsom,
   at det hele ikke kan nås på 23,5 s (`_naar_det()`), drejes der ikke.
5. **`_mangler()` og `_flet()`**: den oprejste læsning gælder, men linjer, som
   kun billedet, som det kom, har, læses og hentes ind (ingen af den oprejste læsnings bokse
   rummer linjens midtpunkt, og linjen rummer ingen af deres). Målt
   på de 53: 37 linjer på 19 fotos, de fleste løse tal og bogstaver — men
   én stod midt i en ingrediensliste og havde mandelsmør i. At dreje
   billedet må ikke koste en linje, den gamle læsning havde.

Siden 0.46.1 læses tegnene kun i det oprejste billede, plus de portioner, der har
en manglende linje i sig. Hele portioner, for en linje fyldes op til den bredeste i sin
portion og kunne ellers blive læst en anelse anderledes. Målt på 103 rigtige fotos: samme
tekst på dem alle, og 3,6 s mod 4,6 s for en pakke på siden.

Mangler trinene (en anden RapidOCR end den låste), læses der som før, og
det står i loggen. **Opgraderer du RapidOCR, så kør
`tests/test_ocr_retning.py` og en pakke på siden igennem.**

**`laeseorden()`** — rækkefølgen bagefter. Stod billedet opret fra
begyndelsen, er det `i_spalter()` præcis som før. Blev det drejet opret,
gøres to ting mere:

- **`opret()`** retter den hældning, der er tilbage, ud fra tekstens målte
  vinkel. En pakke på siden holdes sjældent lige (16 af de 53 hælder over
  5°), og med ti graders hældning kommer en kort linje ellers efter den
  lange under den.
- **`_afsnit()`** (`i_spalter(..., afsnit=True)`): linjer lige under
  hinanden med samme højde og samme venstrekant (eller midte) er ét
  afsnit. Afsnittene findes FØR spalterne, og et afsnit deles aldrig på to
  spalter og skrives i ét stræk. Det klarer to ting, `i_spalter()` ikke
  kan alene: et spaltehul, der er for smalt (så flettes listen med
  næringstabellen), og en linje i hele etikettens bredde over to spalter
  (så lander den i højre spalte og den korte linje under den i venstre,
  og listen mangler sin sidste linje).

De to er **kun slået til for fotos, der blev drejet**, hvor rækkefølgen i
forvejen var tilfældig. På oprette fotos er intet ændret (se hullerne
nederst).

Målt 2026-12-30:

- **Alle 332 gennem tjenestens `ocr()`**: de 279 oprette giver tegn for
  tegn samme tekst som før. De 53 drejede bliver alle fundet og drejet.
- **Rækkefølgen** (»står linjen under Ingredienser-linjen på pakken også
  lige efter den i teksten?«): forkert på 30 af 51 drejede før, 1 af 53
  efter. De oprette, til sammenligning: 36 af 268.
- **Teksten** på de 53: 1858 → 2058 linjer; kendte madord i udklippet
  457 → 669. Udklippet ændres på 49, og alle er set efter: 38 er bedre
  (hele listen, i rækkefølge), 10 er det samme på nær enkelte tegn, og 1
  er dårligere (se hullerne: to linjer slået sammen).
- **Fundene** for fire allergener mod facit: det oversete
  jordbær findes nu, og ingen fund tabes. Falsk rød mælk 1 → 2 (én væk,
  to nye), æg 0 → 1 — alle tre nye står i tekst, der først nu bliver læst
  (se hullerne). Gule fund fra forvanskede sporsætninger forsvinder (banan
  og jordbær 2 → 0).
- **Syntetisk**: 40 oprette fotos drejet som pixels og sendt gennem
  `ocr()`. Retningen findes på 39, 39 og 40 af 40 (90°, 180°, 270°) og er
  aldrig forkert; de to, der ikke findes, læses som før. Ord genfundet i
  forhold til det oprette billede: 96 %, 93 % og 97 % — mod 85 %, 64 % og
  68 % før, og 97 %, når billedet blot gemmes igen. Drejet via EXIF står
  alle 40 opret, og intet er ændret.

## Faldskærmen: `app/ocr.py` (Tesseract)

Bruges kun, når tjenesten ikke svarer (`_fra_tjeneste()` returnerer `None`
ved timeout, fejl, `ok: false` eller tom tekst). Frontend får det at vide
gennem `engine` og en tilføjet hint.

**`apt install tesseract-ocr tesseract-ocr-dan`** — uden den danske
sprogmodel læses danske deklarationer som forvrænget engelsk, og
OCR-testene bliver meningsløse.

Kæden i `read_declaration()`:

1. **`_grayscale()`** — EXIF-rotation, gråtoner, normalisering mod ~300 dpi
   (op hvis under 2200 px, ned hvis over 3200), `autocontrast(cutoff=2)`.
2. **`_binarize()`** — **adaptiv lokal tærskel** i ren PIL: hver pixel mod
   sit lokale gennemsnit (BoxBlur, radius `max(15, side/90)`), tærskel 12
   gråtoner under. Målt mod global Otsu på fotos med lysgradient og
   glansplet: **Otsu 26-42 % konfidens og volapyk, lokal tærskel 86-93 %
   og næsten fejlfri**. På jævnt lys er de ens (~94 %).
3. **`_candidates()`** — prøver begge polariteter (mange danske poser har
   lys tekst på mørk bund).
4. **`_reconstruct()`** — samler ord over konfidenstærsklen i læseorden,
   linjeskift ved ny block/par/line. Grafik og folder bliver til
   lav-konfidens vrøvleord og filtreres væk.
5. **OSD-rotation, hvis konfidens < 65.** Målt på pølser i mørk pose med
   etiketten på langs: uden rotation suppe (38 %), med rotation 73 %.
6. **To-pas-redning, hvis konfidens stadig < 65.** `_find_declaration_crop()`
   → `_crop_ved_markoer()` finder ordet »Ingredienser« fuzzy i ordlisten og
   beskærer til blokken; genlæses med `psm 4` (én spalte) og **tærskel 10**
   — et tabt allergenord er dyrere end et vrøvleord, mennesket alligevel
   ser. Målt på lys tekst på mørkerød pose: 28 % → 72 %, inklusive
   `bananchips* (banan*`, som er dét, matcheren skal se.

## `efterbehandl()` — hvor betydningen lægges på

Deles af begge veje. Kalder `extract_section()` og `clean()` og returnerer:

| felt | betydning |
|---|---|
| `text` | sektionen, eller hele den rensede råtekst hvis udklippet blev tomt |
| `raw` | hele den rensede tekst — det, »Vis hele teksten« viser, og det `_uden_for()` læser (0.30.0) |
| `found_section` | blev der faktisk klippet? **Beregnes, men bruges ingen steder** |
| `confidence` | motorens eget tal |
| `hint` | under 65: »tag et nyt billede tættere på, uden glans« |

**`_spor_omraader()` afgrænser ikke kun på punktum, linjeskift og 200
tegn, men også på `SECTION_MARKERS`** (0.19.0). En sporsætning indeholder
aldrig »Ingredienser:« — uden den grænse kunne området løbe fra
sporfrasen og hen over deklarationen, når OCR havde tabt punktummet, og
så blev en RØD vare gul. Matcheren har den samme grænse i `SEKTIONSORD`.

`extract_section()` er sikkerhedskritisk, selvom det ligner formatering —
se `allergen-regler`-skillen for de tre værn (spor fra begge sider,
`_klippet_forkert()` med sit komma-loft og stærk-markør-regel, og
spor-bagest når udklippet kasseres).

`clean()` retter det, Tesseract gør systematisk: `|` → `l`, bløde
bindestreger, linjeskift midt i en liste, orddeling over linjeskift
(små bogstaver for sig og siden 0.30.0 VERSALER for sig, også ä/ö/ü:
`JORD-\nBÆR` samles, `Gluten- Og` gør ikke), dobbelte kommaer.

## Porten i `main.py`

```python
if res.get("engine") != "rapidocr" and res["confidence"] < 45:
    res["allergens"] = []      # motoren køres slet ikke
```

Kun Tesseract-vejen har porten — rapidocr's scores er ikke sammenlignelige.
Bemærk at `[]` er **truthy i JavaScript**; frontend skal skelne på
`d.allergens?.length`, ellers påstår den, at motoren ikke fandt noget, om
en kørsel der aldrig skete.

Ellers køres alle 17 allergener med `ocr=True` (fuzzy-tolerance), og
resultatet vises som »Efterse på pakken« — aldrig som en dom.

## Fotos på disken

`POST /api/products/{ean}/foto` (`require_curator`, `def` — ikke `async`,
så PIL ikke blokerer event-loopet).

- Deklaration: op til **4096 px** (telefonens egen bredde: at krympe til 4000 kostede et halvt sekund for ingenting), JPEG **q94**, `subsampling=0` — de skal
  kunne LÆSES igen, og farve-underprøvning smører netop de tynde
  bogstavstreger ud. `FOTO_MAX_DEKLARATION`.
- Forside: 1600 px, `FOTO_MAX_FRONT`.
- **Telefonen gør billedet mindre, før den sender** (`krymp()`, 0.46.0): ingredienserne til
  3200 px i kvalitet .8, som læseren alligevel går ned til. Målt på 103 rigtige fotos i en
  rigtig Chrome: 5,3 MB bliver til 0,7, og intet rigtigt fund gik tabt. Gå ikke under 3200:
  ved 2000 blev fire fund svagere.
- Hvert billede får en **miniature på 480 px** (q78) ved siden af — uden
  den henter listen flere MB fuldbillede over mobildata. **Sletning skal
  tage alle filer** (`_slet_fotofiler()`).
- **Læsningen gemmes** ved siden af (`.laest.json`, 0.31.0): kun læserens rå
  tekst, aldrig hvad reglerne sagde, og aldrig Tesseracts. Den laves af én
  baggrundstråd lige efter upload; den, der venter, går foran. Filen gælder kun
  for den læser, der lavede den (`LAESER`, fingeraftryk af `ocr_service/`).
- Filerne ligger under `DATA_DIR/billeder`, ikke som blobs i databasen.

## En linje, læseren så, men ikke kunne læse (0.75.0)

RapidOCR smider en linje under 50 % væk uden et ord, og gennemsnittet siger stadig 92 %. Derfor:

- `_laes_igen()` læser linjer under 85 % igen med over- og underkanten klippet af (14, 22 og 30 %):
  på en skæv eller buet etiket rummer udsnittet lidt af naboerne. Andre farver eller en anden
  formindskelse hjalp ikke. Målt på 192 fotos: intet rigtigt fund tabt, to falske væk.
- Kan den stadig ikke læses, står dens plads i `huller` (numre på linjer i `text`). Selve `text`
  er uændret. `_med_huller()` i `ocr_klient.py` sætter `HUL` (`[???]`) ind, men kun når udklippet
  bliver det samme, og teksten uden mærke dømmes stadig (`mere`).
- Så længe `HUL` står i teksten, foreslås der ikke »fri«, og varen kan ikke svares i flok.

## Målte tal (rapidocr mod Tesseract, 40 af familiens egne butiksfotos)

- **2,8×** så mange rigtige danske ord
- **6×** hurtigere (2 s mod 9 s)
- **nul** tabte allergener
- De tre steder, hvor Tesseract fandt et allergen, rapidocr ikke fandt, var
  **alle falske positiver** fra fuzzy-matchning på grafikstøj — efterprøvet
  mod de fysiske etiketter.

## Korpus af rigtige fotos (0.23.0) — vejen findes nu

`GET /api/korpus` (`require_user`, så en dedikeret `contributor`-konto til
OCR-arbejdet kan læse det uden at kunne bekræfte noget) samler, pr. vare
med mindst ét eget foto eller en deklarationstekst: `ean`, `navn`,
`deklaration`, `deklaration_gik_gennem_bekraeftelse` og `fotos` (fuld
opløsning, ikke miniature). `taget_af`/`taget_af_user_id` er BEVIDST
udeladt — en voksens navn, irrelevant for OCR-arbejdet.

**`deklaration_gik_gennem_bekraeftelse` (`product.source == "manual"`) er
IKKE et facit — den er ikke engang sand eller falsk i den retning, navnet
lyder af.** Den siger kun, at rækkens seneste skrivning gik gennem
`POST .../confirm`, og det er sandt, ELLER falsk, af de forkerte grunde
begge veje:

- **For sand:** en forælder ser OCR-teksten uændret i bekræftelsesfeltet
  og trykker Gem uden at rette et tegn. Feltet bliver `true` på ordret
  OCR-output — måler du OCR-motoren mod det, måler du den mod sig selv.
- **For falsk:** `_ensure_product()` sætter `source = "off"` UBETINGET
  ved enhver frisk OFF-hentning (hver 14. dag), uanset om OFF faktisk
  havde en ingrediensliste denne gang — `p.ingredients_text` rører den
  ikke, men feltet vipper alligevel til `false`, selvom teksten stadig er
  den, et menneske tastede af den fysiske pakke.

Brug feltet som en grov forhåndssortering, aldrig som et facit i et
måleapparat. Den rigtige herkomst — hvornår NETOP denne tekst sidst blev
bekræftet af et menneske, uafhængigt af produktrækkens øvrige felter — er
ikke bygget. Det kræver en beslutning om, at familiens tekst er
autoriteten og OFF vagthund, og hører til hos `allergen-domaene`, fordi
det ligger tæt på `confirm()`-ruten.

`scripts/hent-korpus.py` logger ind (`KORPUS_URL`/`KORPUS_MAIL`, og
`KORPUS_KODEORD` kun hvis den er sat — ellers spørger scriptet
interaktivt med `getpass`, så kodeordet aldrig lander i shell-historikken),
henter korpusset og lægger billeder + `manifest.json` i en mappe UDEN FOR
repoet (`~/allergiscan-korpus` som standard) — idempotent, og den siger
tydeligt, hvor mange par der er BRUGBARE (deklarationsfoto + bekræftet
tekst), ikke bare hvor mange billeder der ligger der.

**CI-vagten mod committede billeder er sat op** (`hygiene`-jobbet i
`.github/workflows/deploy.yml`), men dækker i skrivende stund kun kendte
billed-endelser (`jpe?g|png|heic|webp|gif|tiff?|bmp`) mod en eksplicit
hvidliste. Den dækker IKKE: `manifest.json` (husstandens fulde
varefortegnelse i én fil — den mest sandsynlige fil at få committet fra
en korpusmappe), en fil helt uden endelse, eller `.avif`/`.jfif`/`.dng`/
`.pdf`. Og den kører EFTER et push til et public repo — den stopper
udgivelsen af imaget, ikke selve eksponeringen; kun en lokal
pre-commit-hook gør det. Se ROADMAP.md for den efterprøvede, endnu ikke
anvendte regel, der lukker de huller.

Målt på produktionen 23. august 2026: 20 scannede varer, 3 med fotos (6
billeder), 17 med deklarationstekst, 3 med begge — korpusset er stadig
lille, og et regelsæt eller en pipeline testet mod opdigtet tekst er ikke
testet. Kør scriptet igen, efterhånden som familien bruger appen, før du
tror på et tal.

## Sådan måler du en ændring

Der ligger kun **ét** rigtigt foto i `data-runtime/billeder/`
(`3017620422003_deklaration.jpg`) på udviklingsmaskinen. Hent flere via
korpusset ovenfor, før du stoler på en måling.

```bash
# Tjenesten publicerer INGEN port — den er kun på compose-netværket
# (det er med vilje: kun appen skal kunne nå den). Vil du kalde den
# direkte, så start en engangs-container med en port:
docker compose run --rm -p 8001:8000 ocr
curl -s -F image=@foto.jpg http://localhost:8001/ocr | jq .

# Eller kald den fra appen, hvor den normalt nås:
docker compose exec allergiscan python -c "
from app.ocr_klient import _fra_tjeneste
print(_fra_tjeneste(open('/data/billeder/FIL.jpg','rb').read()))"

# Hele vejen lokalt (uden tjenesten kørende falder den til Tesseract —
# tjek 'engine' i svaret, så du ved hvilken motor du måler)
.venv/bin/python -c "
from app.ocr_klient import laes_deklaration
r = laes_deklaration(open('foto.jpg','rb').read())
print(r['engine'], r['confidence']); print(r['text'])"

pytest tests/test_ocr.py tests/test_ocr_sektion.py tests/test_ocr_klient.py \
       tests/test_ocr_retning.py -q
```

`tests/test_ocr.py` springes over uden `tesseract-ocr-dan` + DejaVu-font.
**Overspringet OCR-test er ikke en grøn OCR-test** — CI kører dem altid.

## Kendte huller (ikke konventioner — huller)

- **`found_section` bruges ingen steder.** Det er gratis signal om, at
  udklippet blev kasseret og hele pakketeksten står i boksen — netop det,
  mennesket har brug for at vide for at fange en falsk rød.
- **Oprette fotos læses stadig uden `afsnit` og uden `opret()`.** Det er
  med vilje, ikke glemt. Målt 2026-12-30 på de 279 oprette: slås de to til,
  falder fejlene i rækkefølgen fra 36 til 4 af 268 — men udklippet ændres
  på 79 fotos og fundene på 9 (blandt de fire allergener: én falsk rød
  mælk forsvinder, én kommer til), og de 79 har ingen set efter. Gør det
  ikke uden det gennemsyn; `laeseorden(..., drejet=90)` på en opret
  læsning viser, hvad der ville ske.
- **Detektoren slår af og til to linjer i hver sin spalte sammen** til én
  boks, og så står en slutmarkør midt i ingredienslisten. Set på 1 af de
  53 drejede, kun i det oprejste billede: »antioxidant (E 301).
  konserverings- Opbevares ved max. 5 °C.« — og halen »middel (E 250)«
  blev klippet af. `_flet()` fanger det ikke, for stedet ER dækket.
- **På hovedet og tre kvarte omgange findes ikke blandt de 332 fotos** —
  de er kun prøvet syntetisk (tallene står under `laes_opret()`).
- **Mere læst tekst giver flere falske røde.** De nye på de drejede
  fotos: fuzzy-træffene `ingefæerpulver`~`ægpulver`, `creating`~`cream`
  (engelsk reklametekst, der begynder ved »Our finest ingredients«),
  `what`~`wheat` og `sesamina`~`sardin` — og `yoghurtutur`, en forvansket
  »yoghurtkultur«, som undtagelsen derfor ikke kender. De hører til i
  `allergen-regler`, ikke her, men de bliver først synlige, når læsningen
  virker.
- **Blokkenes indbyrdes rækkefølge** er stadig `i_spalter()`s: på en tæt
  etiket kan næringstabellen komme før ingredienslisten. Hvert afsnit er
  helt, og udklippet finder listen alligevel.
- **Rapidocr læser æ/ø/å forkert i hver anden forekomst.** Af 250
  »næringsindhold«: 121 rigtige, 70 »ae«, 21 »a«, 17 »e«, 14 »æe«; hver
  tredje »kød« er »kod«. Matcheren tåler det nu (`LAEST`), men alt andet,
  der leder efter danske ord i OCR-tekst, skal også.
- **`_crop_ved_markoer()`s 16-linjers loft** (`y1 = top + 16*h` uden
  slutmarkør) klipper halen af en tætsat deklaration. Aldrig efterprøvet
  mod et rigtigt foto.
- **Mindre billeder læses dårligere** (målt 2026-12-29 på 23 af familiens
  fotos): af 261 kendte ord blev 237 læst i fuld størrelse, 227 ved 2400 px,
  216 ved 2000 px — og ved 1600 px blev mælken i en rigtig vare IKKE set.
  Skalér derfor ikke deklarationen ned for at vinde tid.
- **onnxruntime skal have sit trådtal at vide.** Uden startede den en tråd pr.
  kerne på værten og stod i vejen for sig selv bag `cpus: 4`: 3,3 s mod 2,1 s.
- **Billedet uploades kun én gang siden 0.28.0**: `#ocrBtn` gemmer via `/foto`
  og læser så den gemte kopi via `/foto/{slags}/{id}/laes`. `/api/ocr` er
  tilbage som reserve, når billedet ikke kunne gemmes. Deklarationen skaleres
  bevidst IKKE i browseren (canvas-JPEG underprøver farven og smører tynde
  streger ud); det gør kun forsiden.
- **`Dockerfile.ocr` har ingen `--start-period`** på sit healthcheck.
  Modellerne indlæses i baggrunden lige efter opstart (0.28.0).

## Næste skridt, hvis OCR skal videre

I rækkefølge efter hvad der giver mest for familien:

1. **Flere rigtige fotos.** Alt herunder er gætværk uden dem. 40 blev brugt
   til at vælge motor; der ligger ét i repoet. Vejen til at hente dem er
   nu bygget (`GET /api/korpus`, `scripts/hent-korpus.py`, 0.23.0), og
   CI-vagten mod committede billeder er sat op — det, der mangler, er at
   udvide dens dækning (se ROADMAP.md for den efterprøvede regel) og at
   nogen bruger scriptet nok gange til at korpusset bliver stort nok til
   at sige noget.
2. **Vis `found_section` i bekræftelsesskærmen** — »appen kunne ikke finde
   ingredienslisten, her er hele teksten«. Ét felt, der allerede beregnes.
3. **Nedskalering i browseren** før upload. Fjerner dobbelt-uploadet, den
   lange ventetid og størrelsesgrænserne på én gang.
4. **Afsnitslæsningen på oprette fotos** (se hullerne ovenfor): gennemse
   de udklip, der ændres, og slå `afsnit` til for alle, hvis de holder.
5. **Linjestruktur i `_klippet_forkert()`.** Kommaet alene kan ikke skelne
   en dansk næringstabel fra en ingrediensliste (kommaet er også
   decimaltegn), men rå OCR-tekst HAR linjestruktur, og den er ubrugt.
6. **En sprogmodel-fri stavekontrol mod et dansk ingrediensleksikon** —
   `app/ingredients.py` indeholder allerede familiens eget korpus.
