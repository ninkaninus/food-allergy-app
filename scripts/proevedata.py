"""
Opdigtede varer og brugere til prøvekopien. Køres af scripts/proeveapp.sh INDE i den.

Alt går gennem appens egne ruter, som en telefon ville gøre det. Kun brugerne
oprettes direkte, fordi den første administrator ikke har nogen til at oprette sig.
"""
import io
import os
import secrets
import sys

import httpx
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import delete, select

# Slettes en vare, eller får den et svar, må det ALDRIG være i driften.
if os.getenv("DATABASE_URL") or os.getenv("OFF_BASE_URL") != "http://127.0.0.1:9":
    sys.exit("Det her er ikke prøvekopien. Intet er gjort.")

from app.auth import hash_password
from app.db import SessionLocal, default_household
from app.models import Telefonlogin, User

ROLLER = {"mor": ("Mor (administrator)", "admin"), "far": ("Far (forælder)", "curator"),
          "dagplejer": ("Dagplejer", "contributor")}
# Valgt tilfældigt. Skriv ALDRIG familiens egne her: repoet er offentligt.
LAANT = "laant-"
TJEKKES = {"maelkeprotein", "fisk", "sesam"}


def billede(*linjer: str) -> bytes:
    """En tegnet pakke, som læseren kan læse. Ingen rigtige fotos i repoet."""
    img = Image.new("RGB", (1200, 900), "white")
    d = ImageDraw.Draw(img)
    skrift = ImageFont.load_default(size=70 if len(linjer) < 4 else 44)
    for n, linje in enumerate(linjer):
        d.text((60, 80 + n * (130 if len(linjer) < 4 else 80)), linje, fill="black", font=skrift)
    ud = io.BytesIO()
    img.save(ud, "JPEG", quality=90)
    return ud.getvalue()


def main() -> None:
    koder = {k: secrets.token_urlsafe(15) for k in ROLLER}
    with SessionLocal() as db:
        hh = default_household(db).id
        for k, (navn, rolle) in ROLLER.items():
            if db.scalar(select(User).where(User.email == f"{k}@example.dk")) is None:
                db.add(User(household_id=hh, email=f"{k}@example.dk", name=navn, role=rolle,
                            password_hash=hash_password(koder[k])))
        db.commit()
    som = {}
    for k in ROLLER:
        som[k] = httpx.Client(base_url="http://127.0.0.1:8000", timeout=90)
        som[k].post("/api/auth/login", json={"email": f"{k}@example.dk", "password": koder[k]}).raise_for_status()
    # Med FLERE_FAMILIER=1 skal forældre have telefonens login, før de må svare. Det kan et script
    # ikke slå til, så de låner en nøgle, mens varerne lægges ind, og står uden bagefter.
    with SessionLocal() as db:
        for u in db.scalars(select(User).where(User.role != "contributor")).all():
            db.add(Telefonlogin(user_id=u.id, nummer=LAANT + str(u.id), offentlig="", alg=0, rp_id="laant.invalid", navn="lånt"))
        db.commit()
    mor, dagplejer = som["mor"], som["dagplejer"]
    profil = mor.get("/api/profiles").json()[0]
    for a in profil["allergens"]:
        mor.post(f"/api/profiles/{profil['id']}/allergens", json={"slug": a["slug"], "active": a["slug"] in TJEKKES})

    def foto(hvem, ean, slags, *linjer):
        hvem.post(f"/api/products/{ean}/foto?slags={slags}",
                  files={"image": ("x.jpg", billede(*linjer), "image/jpeg")}).raise_for_status()

    def vare(nr, navn, tekst, svar):
        ean = f"57000001{nr:05d}"
        foto(mor, ean, "front", *navn.upper().split(" ", 1))
        mor.post(f"/api/products/{ean}/navn", json={"name": navn}).raise_for_status()
        mor.post(f"/api/products/{ean}/confirm", json={"ingredients_text": tekst, "verdicts": {
            s: "contains" if s in svar else "free" for s in TJEKKES}}).raise_for_status()

    vare(1, "Prøve rugbrød", "Rugmel, vand, surdej, salt", ())
    vare(2, "Prøve margarine", "Rapsolie, vand, kokosolie, salt", ())
    vare(3, "Prøve pastaskruer", "Semulje af durumhvede", ())
    vare(4, "Prøve havregryn", "Finvalsede havregryn", ())
    vare(5, "Prøve fiskefilet", "Torsk (70 %), hvedemel, rapsolie", ("fisk",))
    vare(6, "Prøve chokolade", "Sukker, kakaosmør, sødmælkspulver", ("maelkeprotein",))
    # Det, der venter på svar: sendt af dagplejeren, uden navn og med spor.
    foto(dagplejer, "5700000100101", "front", "PLANTE", "MARGARINE")
    foto(dagplejer, "5700000100101", "deklaration", "Ingredienser:", "rapsolie, vand, kokosolie,", "salt, emulgator.",
         "Kan indeholde spor af mælk.")
    foto(dagplejer, "5700000100118", "deklaration", "Ingredienser:", "majs, vand, salt,", "sukker.", "Netto 300 g")

    with SessionLocal() as db:
        db.execute(delete(Telefonlogin).where(Telefonlogin.nummer.startswith(LAANT)))
        db.commit()

    print(f"\nPrøvekopien kører på {sys.argv[1]}\n")
    for k, (navn, _) in ROLLER.items():
        print(f"  {navn:22} {k}@example.dk   {koder[k]}")
    print("\nAlt i den er opdigtet. Stop den igen med: scripts/proeveapp.sh stop\n")


main()
