"""
Open Food Facts-klient.

OFF beder udtrykkeligt om en beskrivende User-Agent. Uden den bliver du
rate-limited. Sæt OFF_USER_AGENT i .env med din egen kontaktadresse.
"""

from __future__ import annotations

import os

import httpx

from .version import VERSION

BASE = os.getenv("OFF_BASE_URL", "https://world.openfoodfacts.org")
UA = os.getenv("OFF_USER_AGENT", f"AllergiScan/{VERSION} (selfhosted; kontakt@example.dk)")

FIELDS = ",".join(
    [
        "code",
        "product_name",
        "product_name_da",
        "brands",
        "quantity",
        "image_front_small_url",
        "ingredients_text",
        "ingredients_text_da",
        "ingredients_text_en",
        "ingredients",
        "ingredients_n",
        "unknown_ingredients_n",
        "allergens_tags",
        "traces_tags",
        "countries_tags",
        "last_modified_t",
    ]
)


class Lookup(dict):
    """Fladt resultat. found=False betyder 'ikke i OFF' — ikke 'sikker'."""


def _tekst(v, laengde: int | None = None) -> str | None:
    """
    Alle kan rette i OFF, og Postgres afviser det, SQLite sluger: et felt, der
    er for langt, eller et nul-tegn. Så kunne en bekræftet vare ikke åbnes.
    Nul-tegnet FJERNES (ikke mellemrum), så et ord ikke bliver delt i to.
    """
    if not isinstance(v, str):
        return None
    return v.replace("\x00", "")[:laengde] or None


def _maerker(v) -> list[str]:
    v = [v] if isinstance(v, str) else v      # én streng må ikke tabe en advarsel
    return [m.replace("\x00", "") for m in v if isinstance(m, str)] if isinstance(v, list) else []


async def fetch_product(ean: str, timeout: float = 8.0) -> Lookup:
    url = f"{BASE}/api/v2/product/{ean}"
    async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": UA}) as c:
        try:
            r = await c.get(url, params={"fields": FIELDS})
        except httpx.HTTPError as e:
            return Lookup(found=False, error=f"netværksfejl: {e}")

    if r.status_code == 404:
        return Lookup(found=False, error=None)
    if r.status_code != 200:
        return Lookup(found=False, error=f"OFF svarede {r.status_code}")

    try:
        body = r.json()
    except ValueError:
        body = None
    # En fejlside med status 200 er ikke »findes ikke« — varen er ikke slået op.
    if not isinstance(body, dict):
        return Lookup(found=False, error="OFF svarede ikke med data")
    if body.get("status") != 1:
        return Lookup(found=False, error=None)

    p = body.get("product")
    if not isinstance(p, dict):
        p = {}

    # Foretræk dansk ingrediensliste. Falder tilbage til generisk, så engelsk.
    text, lang = None, None
    for key, code in (
        ("ingredients_text_da", "da"),
        ("ingredients_text", None),
        ("ingredients_text_en", "en"),
    ):
        val = (_tekst(p.get(key)) or "").strip()
        if val:
            text, lang = val, code or "?"
            break

    return Lookup(
        found=True,
        error=None,
        ean=p.get("code") or ean,
        name=_tekst(p.get("product_name_da"), 400) or _tekst(p.get("product_name"), 400),
        brand=_tekst(p.get("brands"), 200),
        quantity=_tekst(p.get("quantity"), 80),
        image_url=_tekst(p.get("image_front_small_url"), 2000),
        ingredients_text=text,
        ingredients_lang=lang,
        ingredients=p["ingredients"] if isinstance(p.get("ingredients"), list) else [],
        ingredients_n=p.get("ingredients_n"),
        unknown_ingredients_n=p.get("unknown_ingredients_n"),
        off_allergen_tags=_maerker(p.get("allergens_tags")),
        off_trace_tags=_maerker(p.get("traces_tags")),
        countries=p.get("countries_tags") or [],
        last_modified=p.get("last_modified_t"),
    )
