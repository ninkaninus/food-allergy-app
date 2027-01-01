"""
Mappen på papir: hvilken vare står på hvilket ark, og hvilke ark skal skiftes (0.77.0)?

En side, der er skrevet ud, sidder i en mappe hos en anden. Derfor bliver en vare på sit ark, så
længe den er med: kommer der en ny til, eller falder en ud, er det kun DET ark, der skal skiftes.
Stod de i alfabetisk orden, rykkede én ny vare alle dem efter sig, og så skulle det hele skrives ud igen.

Kun opdeling. Hvad der er grønt, afgør main.py, og intet her kan sætte en vare på papiret.
"""

from __future__ import annotations

import hashlib
import json

LOESE = "Frisk frugt og grønt"
PR_ARK, PR_ARK_LOESE = 12, 58       # samme mål som i index.html, se ARK_HOEJDE


def fane(vare: dict) -> str:
    return LOESE if vare["loes"] else vare["gruppe"]


def aftryk(varer: list[dict]) -> str:
    """Det, varerne kendes på. Butikken tæller ikke: den er til at handle efter, og en ny skal ikke koste et ark. Den kommer med næste gang."""
    return hashlib.sha256(json.dumps([[v["ean"], v["navn"], v["maerke"], v["mini_url"]] for v in varer],
                                     ensure_ascii=False).encode()).hexdigest()[:16]


def _fordel(varer: list[dict], gamle: list[dict], plads: int) -> list[list[dict]]:
    """`gamle`: arkene, som de er skrevet ud, i orden. Et ark, der er blevet tomt, bliver stående tomt."""
    alle = {v["ean"]: v for v in varer}
    ark = [[alle.pop(e) for e in g["eans"] if e in alle] for g in gamle]
    roerte = [i for i, (a, g) in enumerate(zip(ark, gamle)) if len(a) < len(g["eans"])]
    nye = sorted(alle.values(), key=lambda v: (v["navn"].lower(), v["ean"]))
    # Først dér, hvor arket alligevel skal skiftes, så på det sidste, og til sidst på et nyt.
    for i in [*roerte, *range(len(ark) - 1, -1, -1)]:
        ledige = plads - len(ark[i])
        if ledige > 0 and nye:
            ark[i] += nye[:ledige]
            nye = nye[ledige:]
    return ark + [nye[i:i + plads] for i in range(0, len(nye), plads)]


def ark(varer: list[dict], skrevet: dict[str, dict[int, dict]], orden: list[str]) -> list[dict]:
    """
    `skrevet`: {fane: {nr: {"eans", "navne", "aftryk", "at"}}}, det, der sidder i mappen nu.

    Hvert ark siger selv, hvad der skal ske: `ny` (sæt ind), `vaek` (navne, der IKKE må være med
    mere: arket skal ud), `nye` (navne, der er kommet til), `rettet` (kun navn, mærke eller billede),
    og `tomt` (tag det ud, der kommer ikke et nyt).
    """
    faner: dict[str, list[dict]] = {}
    for v in varer:
        faner.setdefault(fane(v), []).append(v)
    ud, groen = [], {v["ean"] for v in varer}
    for navn in sorted({*faner, *skrevet}, key=lambda f: (orden.index(f) if f in orden else len(orden), f)):
        foer = skrevet.get(navn, {})
        numre = sorted(foer)
        fordelt = _fordel(faner.get(navn, []), [{"eans": foer[n]["eans"] or list(foer[n].get("maaske") or ())} for n in numre], PR_ARK_LOESE if navn == LOESE else PR_ARK)
        fri = (n for n in range(1, 10**6) if n not in foer)
        for i, vs in enumerate(fordelt):
            nr = numre[i] if i < len(numre) else next(fri)
            g, eans, a = foer.get(nr), [v["ean"] for v in vs], aftryk(vs)
            # En vare, der er flyttet til en anden slags, er stadig grøn: arket skal skiftes, men det haster ikke.
            vaek = [n for e, n in zip(g["eans"], g["navne"]) if e not in groen] if g else []
            flyttet = any(e not in eans and e in groen for e in g["eans"]) if g else False
            # `maaske`: skrevet ud, men ingen har svaret på, om siden kom i mappen. Så må den kun give FLERE advarsler.
            vaek += [n for e, n in (g.get("maaske") or {}).items() if e not in groen and e not in g["eans"]] if g else []
            nye = [v["navn"] for v in vs if v["ean"] not in g["eans"]] if g else []
            ud.append({"fane": navn, "nr": nr, "eans": eans, "aftryk": a, "ny": g is None, "vaek": vaek, "nye": nye, "tomt": not vs,
                       "rettet": bool(g and not vaek and not nye and (flyttet or (vs and g["aftryk"] != a))), "skrevet": g["at"] if g else None})
    return sorted(ud, key=lambda x: (orden.index(x["fane"]) if x["fane"] in orden else len(orden), x["fane"], x["nr"]))
