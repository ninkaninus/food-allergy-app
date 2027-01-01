"""
Hvad man søger på, og hvad varen så kan hedde.

»Hvilket smør må jeg købe?« er spørgsmålet, og svaret hedder sjældent smør,
når man ikke tåler mælk: det hedder »Stege- og bagemargarine«. Uden det her
fandt en søgning på »smør« ikke den margarine, familien selv har bekræftet.

Det er KUN til at finde navne frem. Intet her rører en dom: hvad en vare er,
afgør _verdict_rows() alene, og et ord for meget giver en række for meget i
listen — ikke en grøn vare.
"""

from __future__ import annotations

# Nøglen er det, der søges på. Værdierne er begyndelsen på et ord i navnet, og
# på fem bogstaver eller mere også midt i eller bagest i et sammensat ord.
# Skriv dem, som de står på pakken; æ/ø/å er lige meget.
OGSAA: dict[str, tuple[str, ...]] = {
    "smør": ("margarine", "bagemargarine", "stegemargarine", "plantemargarine",
             "minarine", "smørbar", "plantefedt", "butter"),
    "margarine": ("smørbar", "plantefedt", "minarine", "plantesmør"),
    "mælk": ("milk", "drik", "havredrik", "sojadrik", "mandeldrik", "risdrik",
             "kokosdrik", "plantedrik", "barista"),
    "havremælk": ("havredrik", "oatmilk", "oatdrink"),
    "sojamælk": ("sojadrik", "soyamilk", "soymilk"),
    "mandelmælk": ("mandeldrik", "almondmilk"),
    "rismælk": ("risdrik", "ricemilk"),
    "kokosmælk": ("coconutmilk", "kokosdrik"),
    "plantemælk": ("plantedrik", "havredrik", "sojadrik", "mandeldrik", "risdrik"),
    "fløde": ("cream", "cuisine", "madlavning", "piskecreme"),
    "yoghurt": ("yogurt", "joghurt", "skyr", "gurt", "syrnet", "fermenteret"),
    "ost": ("cheese", "feta", "mozzarella", "parmesan", "cheddar", "revet"),
    "is": ("ispind", "vaniljeis", "sorbet", "ice"),
    "brød": ("bolle", "baguette", "flute", "toast", "pita", "ciabatta", "knækbrød",
             "rugbrød", "franskbrød", "naan", "tortilla", "wrap", "bread"),
    "boller": ("bolle", "bun"),
    "kage": ("kager", "småkage", "muffin", "gifflar", "cookie", "brownie", "cake"),
    "kiks": ("digestive", "cookie", "småkage", "cracker", "biscuit"),
    "pasta": ("penne", "pastaskruer", "fusilli", "spaghetti", "makaroni", "macaroni",
              "lasagne", "tagliatelle", "farfalle", "fettuccine", "tortellini", "nudler"),
    "ris": ("jasminris", "basmati", "grødris", "risotto", "rice"),
    "mel": ("hvedemel", "rugmel", "majsmel", "flour"),
    "morgenmad": ("havregryn", "müsli", "musli", "granola", "cornflakes", "havrefras", "flakes"),
    "müsli": ("musli", "granola"),
    "mayonnaise": ("mayo", "remoulade"),
    "dressing": ("mayo", "remoulade", "ketchup", "sauce"),
    "sovs": ("sauce", "sås"),
    "sauce": ("sovs", "sås"),
    "pålæg": ("skinke", "salami", "leverpostej", "rullepølse", "spegepølse",
              "hamburgerryg", "hummus", "makrel"),
    "chokolade": ("choko", "chocolate", "kakao", "nutella", "nougat"),
    "slik": ("vingummi", "lakrids", "bolsje", "karamel", "skumfidus", "candy"),
    "chips": ("snack", "popcorn", "nachos", "tortilla", "crisps"),
    "saft": ("juice", "nektar", "most", "saftevand"),
    "juice": ("saft", "nektar", "most", "appelsinjuice", "æblejuice"),
    "te": ("tea", "tee", "iste"),
    "fisk": ("fiske", "tun", "laks", "makrel", "torsk", "sild", "rogn"),
    "bønner": ("kikært", "linser", "beans"),
    "tomat": ("tomato", "ketchup", "passata"),
    # Ental og flertal, hvor ordet skifter undervejs. Resten finder søgningen selv.
    "kartoffel": ("kartofler",),
    "gulerod": ("gulerødder",),
    "persillerødder": ("persillerod",),
    "fersken": ("ferskner",),
    "ferskener": ("ferskner",),
    "figen": ("figner",),
    "daddel": ("dadler",),
    "agurker": ("agurk",),
    "kiwier": ("kiwi",),
    "mangoer": ("mango",),
    "avokado": ("avocado",),
    "avocadoer": ("avocado",),
    "peberfrugter": ("peberfrugt",),
    "auberginer": ("aubergine",),
    "limefrugt": ("lime",),
}
