"""
Den frugt og det grønt, man finder i et dansk supermarked. Lægges i appen fra start
(0.44.0), så ingen skal skrive dem ind, og så en søgning på »banan« svarer med det samme.

De er varer uden stregkode (LOES i main.py), og INGEN af dem er svaret på forhånd: dem,
allergilisten nævner, er røde af sig selv, og resten skal familien svare for.

Rækkefølgen er numrene. Nye skrives altid SIDST, og ingen fjernes: et nummer, der
skifter betydning, ville flytte et svar fra én frugt til en anden.
"""

# Dem, familien selv tilføjer, får numre herfra, så de to rækker aldrig støder sammen.
EGNE_FRA = 500_000_000

NAVNE = tuple(n.strip() for n in """
Æbler, Pærer, Bananer, Appelsiner, Blodappelsiner, Mandariner, Klementiner, Citroner, Lime, Grapefrugt, Pomelo, Kumquat,
Vindruer, Blommer, Ferskner, Nektariner, Abrikoser, Kirsebær, Mirabeller, Jordbær, Hindbær, Blåbær, Brombær, Solbær, Ribs,
Stikkelsbær, Tranebær, Tyttebær, Hyldebær, Havtorn, Kiwi, Mango, Ananas, Papaja, Passionsfrugt, Granatæble, Vandmelon,
Honningmelon, Galiamelon, Cantaloupemelon, Avocado, Figner, Dadler, Kaki (sharonfrugt), Litchi, Physalis, Dragefrugt,
Stjernefrugt, Kokosnød, Kvæder, Rabarber,
Agurk, Tomater, Cherrytomater, Peberfrugt, Chili, Gulerødder, Kartofler, Søde kartofler, Rødbeder, Pastinak, Persillerod,
Knoldselleri, Bladselleri, Jordskokker, Radiser, Ræddike, Kinaradise, Majroer, Kålrabi (glaskål), Kålroer, Løg, Rødløg,
Skalotteløg, Forårsløg, Porrer, Hvidløg, Broccoli, Blomkål, Romanesco, Hvidkål, Rødkål, Spidskål, Savojkål, Kinakål,
Grønkål, Palmekål, Rosenkål, Pak choi, Spinat, Rucola, Icebergsalat, Hovedsalat, Romainesalat, Hjertesalat, Feldsalat,
Julesalat, Radicchio, Squash, Aubergine, Butternut squash, Hokkaidogræskar, Græskar, Majskolber, Ærter, Sukkerærter,
Grønne bønner, Hestebønner, Edamamebønner, Bønnespirer, Asparges, Artiskokker, Fennikel, Okra, Champignoner, Portobello,
Østershatte, Kantareller, Shiitake, Karl Johan-svampe, Ingefær, Gurkemeje, Peberrod, Citrongræs, Karse, Persille, Dild,
Purløg, Basilikum, Koriander, Mynte, Timian, Rosmarin, Oregano, Estragon, Salvie, Ramsløg
""".replace("\n", " ").split(","))

# Nogle, der ikke tåler det første, reagerer også på de andre. Det er ikke sikkert, og
# appen gør dem hverken røde eller gule. Men de bliver ikke svaret i flok: familien skal
# tage stilling til netop dem. (Stenfrugter, brombær og hindbær, natskyggefamilien, og de
# frugter, der følges med banan og avocado ved latexallergi.)
FOELGES = {
    "fersken": ("Abrikoser", "Nektariner", "Blommer", "Mirabeller", "Kirsebær", "Æbler", "Pærer", "Kvæder"),
    "abrikos": ("Ferskner", "Nektariner", "Blommer", "Mirabeller", "Kirsebær"),
    "hindbaer": ("Brombær", "Jordbær"),
    "brombaer": ("Hindbær", "Jordbær"),
    "jordbaer": ("Hindbær", "Brombær"),
    "banan": ("Avocado", "Kiwi", "Papaja"),
    "kiwi": ("Bananer", "Avocado", "Papaja"),
    "avocado": ("Bananer", "Kiwi", "Papaja"),
    "tomat": ("Peberfrugt", "Chili", "Aubergine", "Kartofler", "Physalis"),
    "selleri": ("Persillerod", "Pastinak", "Gulerødder", "Fennikel", "Persille", "Dild", "Koriander"),
    "jordnoed": ("Ærter", "Sukkerærter", "Grønne bønner", "Hestebønner", "Edamamebønner", "Bønnespirer"),
    "soja": ("Ærter", "Sukkerærter", "Grønne bønner", "Hestebønner", "Bønnespirer"),
    "sennep": ("Rucola", "Karse", "Peberrod", "Radiser"),
}


# De samme, som folk også skriver dem. Kun til at holde dem for sig.
FOELGES_OGSAA = {
    "fersken": ("morel", "svesk"), "abrikos": ("morel", "svesk"), "banan": ("papaya",), "avocado": ("papaya", "pisang"), "kiwi": ("papaya", "pisang"),
    "tomat": ("snackpeber", "rød peber", "gul peber", "grøn peber", "spidspeber", "paprika", "chilli"),
}


def _stamme(navn: str) -> str:
    """»Blommer« og »blomme« er det samme. Hellere holde én for meget for sig end én for lidt."""
    n = navn.casefold()
    for ende in ("er", "r", "e", "s"):
        if n.endswith(ende) and len(n) - len(ende) >= 3:
            return n[:-len(ende)]
    return n


def foelges_med(navn: str, slugs) -> list[str]:
    """Hvilke af familiens allergener følges den tit med? Også når familien selv har
    skrevet den, i ental, eller som en sort: »Gul kiwi«, »Sveskeblomme«."""
    n = navn.casefold()
    return [s for s in slugs if any(_stamme(f) in n for f in FOELGES.get(s, ())) or any(
        f in n for f in FOELGES_OGSAA.get(s, ()))]
