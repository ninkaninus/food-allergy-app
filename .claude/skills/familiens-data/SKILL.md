---
name: familiens-data
description: Hvilke persondata AllergiScan gemmer, hvorfor, hvor længe, og hvem der kan se dem — plus hvor data forlader systemet. Slå op ved enhver ændring i models.py, adgangsmodellen, fotos, importen, logning eller kald til tredjepart.
---

# Persondata i AllergiScan

Efterprøvet mod `app/models.py`, `app/auth.py`, `app/main.py`, `app/off.py`,
`Dockerfile`, `Dockerfile.ocr`, `docker-compose.yml` og
`app/static/index.html` 4. september 2026 (efter 0.25.0), med rigtige kald mod en
kørende uvicorn og en OFF-stub. **UKENDT** betyder, at ingen har taget
stilling — det er en to-do-liste, ikke felter, der skal fyldes med gæt.

## Det, der gør dette projekt særligt

Databasen indeholder **helbredsoplysninger om et mindreårigt barn**:
rækkerne i `profile_allergen` er "hvad reagerer dette barn på" — særlig
kategori efter GDPR art. 9.

Siden 0.20.0 er der hverken et navn på profilen eller en fødevaredagbog
(`Profile.name` holdes tom, `scan` er droppet — se »Afgjort«). Det gør
oplysningen mindre, ikke uskadelig: husstanden er stadig identificerbar
af domænet. `imported_product.valideret_mod` — en konstant (en liste
af allergener) på ~583 offentlige rækker, altså barnets allergensæt
udledt af gentagelsen — er selv væk i 0.25.0, se »Afgjort«.

Det er ikke en grund til at gøre appen tungere. Det er grunden til, at
"det ligger jo bare på vores egen server" ikke er et argument, der holder,
hvis noget først forlader den.

## Beholdning

| Felt | Formål | Opbevaring | Hvem kan se det |
|---|---|---|---|
| `Profile.name` | INTET. Kolonnen findes (NOT NULL), men holdes tom | Ryddes ved HVER opstart, `init_db()` | Ingen. Sendes i intet svar; efterprøvet med en base, der havde et navn i sig |
| `ProfileAllergen.allergen_id/severity/active` | Hvad barnet ikke tåler — hele appens formål | Lever med profilen | **Alle indloggede, også `contributor`** (`/api/profiles`, `/api/scan`). En fremmeds opslag vurderer alle 17, så svaret ikke røber de fire |
| `Product` med ean `99999…` på 14 cifre (0.44.0) | Frugt og grønt uden stregkode. `navn_manuelt` og `ingredients_text` er det samme, og ændres navnet, gælder de gamle svar ikke | Til en admin sletter den | Som andre varer: navn og svar er åbne for alle. Kun indloggede kan oprette dem |
| `ProfileAllergen.severity`, `Verdict.spor_valg` (0.42.0) | Gælder allergien også spor, og hvad gjaldt, da svaret blev givet | Lever med profilen og svaret | Valget kun til indloggede (`/api/profiles`). `spor_ok` i `/api/scan` er altid falsk uden login, så en fremmed ikke kan se familiens valg |
| `User.email` | Login-identitet; nøglen der matcher proxy-/Access-identitet | UKENDT — ingen sletterute | Egen via `/api/auth/me`; ALLE husstandens mails via `/api/auth/users` (`require_admin`, 0.20.0) |
| `User.name` | Gemmes som `decided_by` på domme og `taget_af` på fotos | UKENDT — ingen sletterute | `decided_by` og tidspunktet sendes **kun til curator/admin**, i `hos_jer` på `/api/scan` (0.31.0: »Bekræftet 3. december af …«). `taget_af` sendes **kun til curator/admin** (`_foto_familie()`, strammet i 0.21.0) — ikke til anonyme og ikke til en bidragyder. Hele navnelisten til admin via `/api/auth/users` |
| `User.password_hash` | argon2id. NULL, når brugeren kun kommer ind via proxy/Access | Lever med brugeren | Ingen (hash) |
| `User.midlertidig_til` (0.41.0) | Hvornår en midlertidig adgangskode fra en admin holder op. Så længe den er sat, giver login kun lov til at vælge sin egen | Til brugeren har valgt sin egen, eller får en ny | Ingen dato. Brugeren selv får kun `skal_vaelge` på `/api/auth/me`. Selve koden vises én gang hos den admin, der gav den, og lægges i en mail, admin selv sender; appen sender og gemmer den ikke i klartekst |
| `User.role` (`contributor`/`curator`/`admin`), `source`, `active`, `last_login` | Adgangsstyring og drift | Lever med brugeren | `role`+`active`+`last_login` til admin via `/api/auth/users`. `source` og `household_id` sendes bevidst IKKE med. Ændres kun af en ANDEN admin, via `POST /api/auth/users/{id}/rettigheder` (0.43.0); »ingen« sætter `active=False`, sletter logins og beskeder, men ingen svar eller billeder |
| `SessionToken.token_hash` | Kun sha256 af cookien gemmes — tabellen er værdiløs, hvis den lækker | `expires_at` er 30 dage efter sidste brug (`SESSION_DAYS`, fornyes i `/api/auth/me`), højst et år efter login (`SESSION_MAX_DAYS`). Logout sletter rækken med det samme; udløbne ryddes op, næste gang nogen logger ind | Ingen |
| `SessionToken.user_agent` | Enhedsfingeraftryk; kunne bruges til "log andre enheder ud" | UKENDT — samme som token_hash ovenfor | Den, der har databasen |
| `Verdict.decided_by`, `decided_at`, `note` | Hvem bekræftede hvad hvornår — sporbarhed på en sikkerhedsafgørelse | Indefinit med vilje: dommen ER arbejdet | Alle, der læser en vare |
| ~~`ImportedProduct`~~ | Familiens gamle regneark, 583 varer — TABELLEN ER FJERNET i 0.25.0 (`_drop_imported_product_tabellen()`), ikke kun rækkerne | — | Var før **offentligt** via `/api/soeg` og `/api/scan`, inklusive `valideret_mod`, en konstant på ~583 rækker der udledte barnets fire allergener af gentagelsen. Den lækage er væk sammen med tabellen — se »Afgjort« |
| `ProductPhoto` + filerne under `DATA_DIR/billeder` | Jeres egne fotos af forside og deklaration | FLERE pr. (vare, slags) siden 0.21.0 — intet erstattes automatisk. Lever, til et menneske sletter det | **Offentligt — bevidst.** Fotoet af deklarationen ER dokumentationen bag en bekræftelse. Prisen: stregkoder kan opremses, og billederne er taget i familiens køkken og i butikker. Står som `test_fotoruten_er_bevidst_offentlig`; lukkes med én dependency |
| `ProductPhoto.taget_af` | Hvem tog billedet — kan fra 0.20.0 være en inviteret bidragyder | Lever med billedet; `ondelete="SET NULL"` nulstiller kun `taget_af_user_id`, **navnestrengen bliver stående** | **Kun curator/admin** (`_foto_familie()`, 0.21.0). Ikke til anonyme, og ikke til en bidragyder — heller ikke hendes eget navn. UBESLUTTET: selve billedfilerne er stadig offentlige |
| `ProductPhoto.taget_at` | Hvornår billedet blev taget | Lever med billedet | **Offentligt** — følger med fotosvaret til anonyme. Det er en tidslinje over, hvornår husstanden har fotograferet hvad |
| `Product.navn_manuelt` (0.21.0) | Varenavn, en curator selv skriver — siden 0.26.0 på en HVILKEN SOM HELST vare, ikke kun dem OFF ikke kender | Lever med varen; overskrives ALDRIG af OFF (det var hele pointen) | **Offentligt.** Fritekst, 400 tegn, som en curator skriver og enhver besøgende læser i `/api/scan` og `/api/soeg`. Feltet siden 0.26.0 siger det selv ved indtastningen. Der er ingen fortrydelse ud over at skrive noget andet: `NavnIn` kræver mindst ét tegn, så et manuelt navn kan ikke ryddes fra fladen — men `navn_off` i scan-svaret viser OFF's eget navn, så det kan skrives tilbage i hånden. Feltet ligger adskilt fra `product.name`, så OFF's eget navn står urørt og `attribution()` ikke tæller familiens arbejde som ODbL-materiale |
| `ReviewItem` (ean, reason, status, created_at) | Bekræftelseskøen — arbejdsbunken | Ingen oprydning; løste poster bliver stående | `require_curator`. Nærmeste rest af »adfærd over tid«, men ÉN række pr. (husstand, EAN): ingen gentagelser, ingen profil, ingen anonyme opslag. Vises siden 0.27.0 under »Mangler svar«; `POST /api/queue/{ean}/fjern` (samme krav) lukker posten uden at slette rækken og uden at røre en dom |
| `BeskedModtager` (adresse, p256dh, auth) (0.40.0) | At kunne sende besked til en telefon, der har sagt ja | Til man slår fra, logger ud (også alle steder), eller tjenesten siger 404/410. Højst fem pr. bruger | Ingen. Sendes i intet svar |
| `Varsel` (ean, fra_user_id, created_at) (0.40.0) | »Nogen har sendt noget«, mens der ventes på ro | Minutter: slettes, når der er set på den, uanset om der blev sendt | Ingen |
| `Household.token` | Genereres ved første start; ubrugt i dag | Lever med husstanden | Den, der har databasen |

Ikke persondata, men ODbL-afledt og skal holdes adskilt: `product`,
`ingredient`, `product_ingredient`. Se `NOTICE.md` — `verdict` er
familiens eget arbejde og ligger i sin egen tabel, netop for at
share-alike ikke smitter af.

## Adgangsmodellen: åbent opslagsværk, lukket familie

**Appen ligger på det åbne internet** — Cloudflare Tunnel uden Access
foran. (Adressen står i `.env` på serveren, ikke her: repoet er
offentligt.) Det er med vilje (se
[[aabent-opslagsvaerk]]): alle skal kunne scanne og se, hvad familien har
bekræftet. Kun familien må godkende.

Grænsen er derfor ikke længere »læsning mod skrivning«, men **»opslag mod
familiens egne ting«**. `tests/test_offentlig_flade.py` er det eneste
sted, den grænse står som kode — flyt aldrig en rute fra den ene liste
til den anden uden at ændre den fil.

Fra 0.20.0 er der tre roller oven på »anonym«: `contributor` (inviteret
hjælper — må fotografere og køre OCR), `curator` (familien — må bekræfte)
og `admin` (+ oprette brugere). `POST /api/auth/users` afviser alt andet
end de tre.

| Offentligt (skal blive ved med at være det) | `require_user` (også bidragyder) | `require_curator` | `require_admin` |
|---|---|---|---|
| `GET /api/scan/{ean}` — dommen* | `GET /api/profiles` — allergensættet, uden navn | `GET /api/queue` | `GET /api/auth/users` |
| `GET /api/soeg`, `GET /api/products` | `POST /api/products/{ean}/foto`, `POST .../foto/{slags}/{foto_id}/laes` | `GET /api/diagnostik` | `POST /api/auth/users`, `DELETE /api/products/{ean}` (0.28.0: hele varen med domme og fotos) |
| `GET .../foto/{slags}`, `GET .../foto/{slags}/{foto_id}`, `GET .../fotos` | `POST /api/ocr`, `DELETE .../foto/{slags}/{foto_id}` (kun sit eget) | `POST .../confirm`, `POST .../navn`, `DELETE` af hvem som helsts foto | |
| `/api/allergens`, `/api/version`, `/api/changelog`, `/api/attribution` | `GET /api/korpus` (0.23.0) — se note under tabellen | `POST /api/profiles/{id}/allergens` | |
| `/`, `/static`, `/healthz`, `/api/ingredients/suggest`, `/api/auth/me` | | | |

`/docs`, `/redoc` og `/openapi.json` er slået helt fra (404, efterprøvet).

**Fotoruterne, som de ser ud efter 0.21.0.** Asymmetrien fra 0.20.0 er
væk: en `contributor` må uploade OG slette sit eget igen
(`require_user` + ejerskab afgjort på `taget_af_user_id`, ikke på
navnestrengen). Hun kan ikke længere overskrive familiens billede —
intet erstattes automatisk, alle billeder ligger side om side, og en
curator rydder op. `GET` er stadig åben for alle, så hendes billede er
offentligt læsbart i det sekund, det er uploadet; forskellen er, at hun
nu selv kan trække det tilbage.

`_foto_kan_slette()` er den ENE regel, både `slet_foto()` og
grænsefladen bruger. Deles den op igen, kan appen komme til at vise en
knap, brugeren får 403 på — det var netop fejlen i 0.20.0's
bekræftelsesforløb.

Et `foto_id` er et fortløbende heltal, og `GET .../foto/{slags}/{foto_id}`
er åben. Billederne kan altså opremses af en fremmed, der kender EAN'en.
Bevidst, jf. »åbent opslagsværk« — men det er grunden til, at sletningen
skal kunne nås fra grænsefladen, og ikke kun findes på serveren.

**`GET /api/korpus` (0.23.0), til at måle OCR-arbejdet mod rigtige fotos.**
Samler pr. vare: navn, deklarationstekst,
`deklaration_gik_gennem_bekraeftelse` (`product.source == "manual"` — se
`ocr-deklarationer`-skillen for hvorfor det IKKE er det samme som "et
menneske har set netop dette billede") og fotoenes URL'er. `require_user`,
IKKE fuldt offentlig — men ikke fordi noget her er nyt hemmeligt: hvert
foto og hver deklarationstekst kan allerede hentes anonymt ét ad gangen
andre steder i tabellen ovenfor, og `/api/soeg?q=` udleverer i forvejen
alle EAN'er uden login. "Kender ikke hver EAN i forvejen" er altså ingen
reel beskyttelse; `require_user` er den forsigtige standard for en NY
rute (start lukket), og sparer reelt kun en fremmed for at skulle kalde
flere ruter i stedet for én. `taget_af`/`taget_af_user_id` er BEVIDST
UDELADT fra svaret: en voksens navn, irrelevant for OCR-arbejdet, og et
felt der ikke udleveres her, kan ikke lække. `scripts/hent-korpus.py`
henter det ned til en mappe uden for repoet — se
`.claude/skills/ocr-deklarationer/SKILL.md` og ROADMAP.md.

**Korpusmappen på disken er sin egen kopi, med sine egne regler.** Den
bør kun findes på maskinen hos den, der aktivt arbejder med OCR-målingen
lige nu — ikke ligge permanent på en bærbar eller en delt server — og
skal slettes, når det arbejde er færdigt. Sletter familien et foto eller
en deklaration i appen, forsvinder det IKKE fra en tidligere eksporteret
korpusmappe; eksporten har ingen udløbsdato af sig selv.

\* **`GET /api/scan` svarer FORSKELLIGT alt efter, om der er en bruger.**
For en indlogget: `profile: {id}` (KUN id'et — der er ikke noget navn
mere), og kun barnets aktive allergener vurderes. For en fremmed: `profile` er `null`,
og ALLE 17 vurderes. Det sidste er ikke kosmetik — faldt svaret tilbage
på profilen, ville selve dets LÆNGDE røbe, hvilke fire allergener barnet
reagerer på, uden at nogen havde spurgt.

Indtil 0.19.0 lå `/api/profiles`, `/api/queue` og `/api/diagnostik`
**åbne på internettet** — og `GET /api/scan` sendte barnets navn og de
fire aktive allergener med i svaret, hvis man blot undlod `?allergens=`.
Begge dele blev efterprøvet mod det live site 2026-08-21. Det er
helbredsoplysninger om et mindreårigt menneske (GDPR art. 9).

Det her er stadig den vigtigste enkeltkendsgerning i filen: sådan én
opstår ved, at en rute får lov at eksistere uden at nogen har spurgt,
hvad den viser en fremmed.

`/api/ingredients/suggest` er offentligt og mindre følsomt, men det ER
familiens eget ingredienskorpus, afledt af hvad de har scannet.

**`GET /api/scan/{ean}` skriver stadig — men ikke om fremmede.** Ruten er
åben (det er hele pointen), men opretter kun en vare, når nogen er logget ind
(0.74.0, familiens beslutning). En vare, appen kender, friskes op for alle. Ellers:

- **Et anonymt opslag efterlader INTET.** Efterprøvet 2026-08-23 mod en
  ukendt stregkode: 0 nye rækker i alle tabeller. Siden 0.74.0 heller ikke,
  når OFF kender varen (`tests/test_uden_login_gemmes_intet.py`).
- `profile_id` fra query-strengen **ignoreres** — parameteren står ikke
  længere i `scan()`s signatur overhovedet.
- `?refresh=true` **kræver login**. Ellers kunne en ulogindet kalder
  tvinge et udgående Open Food Facts-kald pr. request.
- **Køen føres kun for indloggede**, og det gælder også en `contributor`:
  hendes opslag kan lægge en post i familiens arbejdsbunke og genåbne en,
  familien har lukket — selv om hun ikke må LÆSE køen. `created_at`
  bevares ved genåbning, så en vare, der køes igen, ikke hopper til toppen.
- **`gemt: bool` i scan-svaret** siger, om opslaget blev ført i køen.
  Frontend viser en linje, når det er `false` — ellers ville familien
  miste kø-poster i tavshed, når deres session var udløbet.

Åben bivirkning, der står tilbage og er accepteret: **produktcachen kan
pumpes op udefra**, og et opslag på en ukendt stregkode koster ét kald
til Open Food Facts. Det er prisen for, at værktøjet er åbent.

Alt, der skriver en DOM, kræver `require_curator`; brugeroprettelse og
brugerlisten `require_admin`; fotoupload og OCR `require_user`.

Der er **ingen ingress, der beskytter noget**. Autorisationen ligger i
appen selv, rute for rute. Det betyder:

- **En ny GET-rute er offentlig, fra det øjeblik den findes.** Der er
  ingen Access til at fange den. Enhver ny rute skal svare på: hvad viser
  den til en fremmed? Og den skal med i
  `tests/test_offentlig_flade.py` — i den ene eller den anden liste.
- Multi-husstand er IKKE målet (se [[aabent-opslagsvaerk]]).
  `default_household()` returnerer den første husstand, og det er
  bevidst: der er én familie, og deres bekræftelser er det offentlige.

## Hvorfor Cloudflare Access valideres kryptografisk

Med Tunnel går trafikken direkte til containeren; der er ingen proxy til at
strimle headere. Havde vi stolet på `Cf-Access-Authenticated-User-Email`,
kunne enhver med netværksadgang til containeren sætte den selv.

`app/cfaccess.py` validerer JWT-signaturen i `Cf-Access-Jwt-Assertion` mod
Cloudflares offentlige nøgler og tjekker `aud`. Det kan ikke forfalskes.

`TRUST_PROXY_AUTH=1` (header-baseret `Remote-User`) er kun sikkert bag en
proxy, der strimler `Remote-*` — se `deploy/Caddyfile.example`. Default er 0,
og der er tests for, at begge headere ignoreres, når de ikke er beviste.

**Fejlede ÅBENT indtil 0.19.0** (rettet og efterprøvet 2026-08-21).
Kontrollen var `if TRUSTED_PROXY_HOSTS and peer not in ...`, så en tom
liste sprang peer-kontrollen helt over: en `Remote-User`-header alene gav
skriveadgang, og `Remote-Groups: admins` en ny admin. Nu returnerer
`_proxy_user()` `None`, når listen er tom — funktionen kan altså godt slås
til igen.

To ting skal stadig være rigtige, før den er sikker:

1. Proxyen SKAL strimle indgående `Remote-*`. Se `deploy/Caddyfile.example`.
2. `TRUSTED_PROXY_HOSTS` skal være én eller flere **eksakte IP-adresser**,
   kommasepareret. Sammenligningen er `peer not in TRUSTED_PROXY_HOSTS` på
   et `set` af strenge — **et CIDR-udtryk matcher aldrig**, og den
   dokumenterede default (`caddy` i `.env.example` og `docker-compose.yml`)
   kan heller ikke: `request.client.host` er en IP fra socket'en, aldrig et
   Docker-servicenavn. Følger man opskriften, fejler login nu lukket i
   stedet for åbent — men det virker stadig ikke.

**Enhver ændring i `auth.py` eller `cfaccess.py` er kontoovertagelses-flade.**
Meld den til vedligeholderen, også når den ser rigtig ud.

## Hvor data forlader systemet

**Beskedtjenesten (0.40.0):** Google, Apple, Mozilla eller Microsoft, alt efter
telefonen, og kun når en forælder selv har slået det til. De ser, at appen sender
noget til den telefon og hvornår. Indholdet er krypteret til telefonen (RFC 8291) og
er kun et antal: aldrig et varenavn, en stregkode eller et allergen. Serveren kan kun
sende til de fire tjenester (`besked.tilladt()`), så en adresse fra en telefon ikke
kan bruges til at kalde noget på hjemmenettet.

- **Open Food Facts** (`app/off.py`): hver scannet EAN sendes til
  `world.openfoodfacts.org` sammen med `OFF_USER_AGENT`, som pr. konvention
  indeholder en rigtig kontaktmail. OFF får dermed en strøm af "denne
  husstand slog denne vare op nu". Det er prisen for varedata, men det er en
  udgående datastrøm, og en ændring, der sender mere end EAN'et, er en
  hændelse — ikke en optimering.
- **Have I Been Pwned** (`app/auth.py`, `CHECK_PWNED_PASSWORDS=1`):
  k-anonymitet — kun de første fem tegn af SHA-1-hashen forlader maskinen.
  Korrekt implementeret; lad være med at "forenkle" det til at sende hele
  hashen.
- **Cloudflare**: al trafik går gennem Tunnel. Der er INGEN Access foran — den ser altså ingen identiteter, og appen kan ikke regne med den.
- **Google Sheets** — VÆK i 0.25.0. `importen` og dermed appens brug af
  `LISTE_URL` er fjernet; se »Afgjort«. `LISTE_URL` findes stadig som en
  ubrugt indstilling i `docker-compose.yml`/`.env.example` (infrastruktur,
  ikke rettet her), men ingen app-kode læser den længere.
- **Produktbilleder fra OFF, hentet af browseren**: `index.html` rendrer
  `p.image_url` direkte, så familiens browser henter billedet fra Open Food
  Facts' egne servere. OFF får dermed BÅDE serverens opslag og et browser-hit
  pr. vist vare — to udgående kanaler, ikke én. Ingen CSP, ingen
  referrer-policy.
- **Logning**: intet personhenførbart må i logs. Stillingen pr. 0.20.0
  (0.20.0 tilføjer ingen `print`/`logger`, og begge Dockerfiles er urørte):
  - Appkoden logger ingenting selv (ingen `logger`/`print` i `app/` eller
    `ocr_service/` uden for `cli.py`).
  - **Adgangsloggen er lukket.** Begge containere starter nu uvicorn med
    `--no-access-log` (`Dockerfile`, `Dockerfile.ocr`). Før skrev den hele
    request-linjen — `GET /api/scan/5701234567890?...&profile_id=1` — altså
    samme fødevaredagbog som `scan`-tabellen, bare uden for databasen og
    uden for backup-modellen.
  - **Ufangede undtagelser er den eneste vej tilbage, og den er stadig
    åben.** SQLAlchemy skriver SQL-parametre i klartekst i tracebacken,
    så en fejlet skrivning kan lægge fritekst- og navnefelter i loggen.
    En `@app.exception_handler(Exception)`, der logger typen og ikke
    `str(e)`, ville lukke den.
  - **De gamle logfiler er der endnu**, og det er et bevidst valg — se
    »Afgjort« nedenfor. `docker-compose.yml` har ingen `logging:`-sektion,
    så json-file-driveren kører uden `max-size`/`max-file`.

## Efterprøvet i orden — så det ikke tages op igen

Målt 23. august 2026 mod en kørende server, anonymt og som hver af de tre
roller, med hvert svar grep'et for seedede navne, mails og stier:

- **Barnets navn er væk.** En base seedet med et navn i `profile.name`
  fik det ryddet til `""` ved næste opstart. Navnet optrådte i intet svar.
- **`scan`-tabellen er væk.** En base med en `scan`-tabel og en række i
  havde ingen `scan`-tabel efter opstart. `DROP TABLE` er idempotent og
  kører hver gang.
- **Ingen anden tabel er en dagbog under et andet navn.** `decided_at`,
  `updated_at`, `fetched_at` og `imported_at` sendes i intet svar.
  `ReviewItem.created_at` er ét tidsstempel pr. vare, kun for indloggede,
  kun bag `require_curator`. Se dog `taget_at` i beholdningen.
- **`/api/profiles` sender præcis `{id, allergens}`** — ingen `name`.
- **`/api/auth/users` sender præcis `{id, email, name, role, active,
  last_login}`** — ingen `password_hash`, `source` eller `household_id`.
  401 anonymt, 403 for contributor OG curator, 200 for admin.
- **`decided_by` og `taget_af` sendes kun til curator/admin** (`_foto_familie()`).
  Alle andre får i `hos_jer` kun at vide, OM varen er tilføjet og besvaret.
- **EXIF og GPS overlever ikke et fotoupload** (PIL-genkodningen), og
  **sletning tager alle tre filer** (`_slet_fotofiler()`) — fuldbillede,
  miniature og den gemte læsning.
- **`Cache-Control: private`** på fotoruten holder Cloudflare fra at
  cache familiens billeder.
- **HIBP-opslaget sender kun `digest[:5]`** med `Add-Padding: true`.
- **OFF får kun EAN'et.** Efterprøvet mod en loggende stub: URL'en
  indeholder stregkoden og en `fields=`-liste, headeren `OFF_USER_AGENT`
  med kontaktmailen. Intet andet forlader maskinen.
- **`Remote-User`, `Remote-Groups` og `Cf-Access-Authenticated-User-Email`
  ignoreres** — også med `TRUST_PROXY_AUTH=1` og tom
  `TRUSTED_PROXY_HOSTS`. Alt gav 401. Fejler LUKKET.
- **Frontend kalder nu `/api/profiles`** ved hvert login (`refreshAuth()`)
  — den gamle note om, at den aldrig rører ruten, gælder ikke længere.
  `/api/queue` røres stadig ikke.

## På disken

- `data-runtime/` og `DATA_PATH` på serveren: databasen og `billeder/`.
  Gitignoreret. Databasen indeholder domme, brugere og barnets profil —
  den hører hjemme i backup, ikke i git.
- Deklarationsfotos gemmes i op til 4096 px, JPEG q94 **uden**
  farve-underprøvning: de skal kunne LÆSES igen, og subsampling smører
  netop de tynde bogstavstreger ud. Forsiden nøjes med 1600 px. Hvert
  billede har en miniature (480 px) ved siden af. **Sletning skal tage
  begge filer** — en glemt miniature er data, der overlevede en sletning.

## Det, der IKKE findes (læs ikke op mod et fantasifoster)

Ingen fødselsdatoer, adresser, telefonnumre, CPR, betalingsdata, ingen
modellering af værger, ingen deling mellem husstande i praksis, ingen
analytics, ingen tredjeparts-scripts i frontend (fonte hentes dog fra
Google Fonts — det er et udgående kald fra brugerens browser).

## Afgjort — tag det ikke op igen

- **`scan`-tabellen er slettet.** Afgjort 23. august 2026 (0.20.0).
  Fødevaredagbogen — hvad blev slået op, hvornår, for hvilken profil —
  blev skrevet siden 0.1.0 og aldrig læst af noget. Vedligeholderens
  begrundelse: **familien scanner ikke alt, barnet spiser**, så loggen
  kunne aldrig blive fuldstændig nok til at finde en synder efter en
  reaktion. Værre end svag — vildledende: man kigger i den, ser
  ingenting, og konkluderer forkert. En log, man ikke kan stole på, er
  dårligere end ingen log, og den var den mest følsomme rest i basen.
  Tabellen droppes én gang i `init_db()`. Foreslå den ikke igen uden en
  konkret læser og en måde at gøre den fuldstændig på.

- **Barnets navn gemmes ikke længere.** Afgjort 23. august 2026 (0.20.0).
  `Profile.name` sendes ikke i noget svar, sættes ikke ved opstart, og
  den eksisterende værdi overskrives. Headeren viser i stedet, HVAD der
  tjekkes for — en hjælper kan efterprøve en liste, men ikke et navn.
  Bemærk ærligt: det fjerner ikke GDPR helt (domænet bærer et efternavn,
  så husstanden er identificerbar), men det flytter data fra »en
  navngiven journal« til »denne app tjekker for fire ting«.

- **Allergensættet kommer fra serveren for alle indloggede.** Afgjort
  23. august 2026. Før valgte hver browser sit eget i `localStorage`,
  så en hjælper kunne slå de forkerte til og få grønt om noget, appen
  ikke havde kigget efter. Nu kan hun ikke vælge forkert, fordi hun ikke
  vælger. Kun `curator`/`admin` kan ændre sættet, og det gælder alle
  indloggede enheder.

- **De gamle containerlogfiler ryddes ikke.** Afgjort 22. august 2026.
  `--no-access-log` stopper nye linjer; det, der allerede står i
  `docker logs`, bliver stående. Begrundelsen er vedligeholderens:
  det er hans eget barn, på hans egen server, og logfilerne forlader
  den ikke. Kildens rettelse (flaget i begge Dockerfiles) var det, der
  betød noget — oprydningen er et driftsstykke uden modtager.
  Vurderingen ville ændre sig, hvis appen nogensinde deles med en anden
  husstand, eller hvis logopsamlingen sendes ud af maskinen.

- **`imported_product`-tabellen er slettet, ikke kun rækkerne.** Afgjort
  4. september 2026 (0.25.0), af produktbeslutning (ingen af arkets 583
  rækker havde en EAN, så ingen af dem kunne nogensinde blive grøn) — men
  med en privatlivsgevinst, der ikke stod noget sted, før denne skill
  blev rettet: `/api/soeg` er en offentlig, ubeskyttet rute, og den
  returnerede før `valideret_mod` — en konstant på ~580 rækker, altså
  barnets fire allergener udledt af gentagelsen — til enhver, uden login.
  Det felt findes ikke længere, og hverken tabellen eller koblingsruten
  (`POST /api/liste/{id}/stregkode`) kan bringes tilbage uden en
  kodeændring. Foreslå den ikke genindført uden en EAN-kilde, der løser
  det oprindelige problem (0 af 583 havde en).

## Åbne spørgsmål, ingen har afgjort

Skriv svaret ind her, når vedligeholderen tager stilling — det er dét, der
stopper den samme diskussion hvert kvartal.

- **Gælder GDPR overhovedet?** Rent privat husholdningsbrug er undtaget
  (art. 2, stk. 2, litra c). Men den ene bruger er en **dagplejer**, altså
  en professionel sammenhæng, og datamodellen er bygget til at kunne deles
  med andre familier. Undtagelsen er derfor ikke oplagt. Juridisk
  spørgsmål — meld op, afgør ikke selv.
- **Skal fotos af deklarationer være ubeskyttede?** De er i praksis
  billeder taget i en butik, men ruten er åben for alle, der når appen.
  0.20.0 gør spørgsmålet skarpere: en inviteret `contributor` kan nu
  lægge et billede på den åbne rute, og kun en curator kan fjerne det
  igen. Det er ikke længere kun familiens egen dømmekraft, der afgør,
  hvad der havner på det offentlige.
- **AFKLARET i 0.21.0 — må en `contributor` overskrive familiens
  deklarationsfoto?** Nej. Flere billeder ligger side om side, intet
  erstattes, og hun kan kun slette sit eget. Til gengæld er der nu ingen
  øvre grænse for, hvor mange billeder en vare kan samle, og ingen
  opbevaringsfrist. Ophobning er et ÅBENT spørgsmål: et deklarationsfoto
  fylder 2–4 MB plus miniature, og appdata følger med i backuppen.
- **Hvad sker der, hvis en bruger skal fjernes?** Der er stadig ingen
  sletterute. `ProductPhoto.taget_af_user_id` har fået
  `ondelete="SET NULL"` (0.21.0, migreret på Postgres), så hendes fotos
  blokerer ikke længere sletningen — men **`taget_af` er en navnestreng
  og bliver stående på billedet**, ligesom `Verdict.decided_by`. En
  sletterute skal derfor rydde de strenge, ellers fjerner den ikke
  personoplysningen, kun kontoen.
