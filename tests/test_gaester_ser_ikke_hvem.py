"""
Uden login må man se, HVAD der er tjekket på en vare, men aldrig familiens liste eller barnets navn (familiens valg,
1. januar 2027). Hver GET-rute i appen prøves, også dem, der kommer til.
"""
from fastapi.routing import APIRoute

import app.main as m
from app.db import SessionLocal, default_household
from app.models import Person

from test_gentjek import EAN, som  # noqa: F401
from test_personer import hus  # noqa: F401

NAVNE = ("Zebedæus", "Kvistgårdine")


def _ruter(ruter):
    for r in ruter:
        if isinstance(r, APIRoute):
            yield r
        elif (under := getattr(getattr(r, "original_router", None), "routes", None) or getattr(r, "routes", None)):
            yield from _ruter(under)


def _stier():
    for r in _ruter(m.app.routes):
        if "GET" in r.methods:
            yield (r.path.replace("{ean}", EAN).replace("{slags}", "front").replace("{foto_id}", "1").replace("{id_}", "1")
                   .replace("{profile_id}", "1").replace("{user_id}", "1").replace("{noegle}", "x" * 20))


def test_ingen_rute_siger_barnets_navn_eller_listen(hus):  # noqa: F811
    mor, anonym = hus["mor"], hus["anonym"]
    with SessionLocal() as db:
        h = default_household(db).id
        db.add_all([Person(household_id=h, navn=NAVNE[0], allergener={}, delt=True, barnet=True),
                    Person(household_id=h, navn=NAVNE[1], allergener={"aeg": "strict"}, delt=True, barnet=False)])
        db.commit()
    assert NAVNE[0] in mor.get("/api/personer").text, "prøven skal selv kunne finde navnet"
    stier = [*_stier(), f"/api/scan/{EAN}?allergens=maelkeprotein,aeg&hvem=1,2", "/api/soeg?allergens=aeg&hvem=1,2", "/api/soeg?q=kiks"]
    assert len(stier) > 25
    svar = {s: anonym.get(s) for s in stier}
    for s, r in svar.items():
        assert r.status_code != 500 and not any(n in r.text for n in NAVNE), s
    # Spørges der uden at sige hvilke, er svaret om ALLE allergener. Et kortere svar ville være listen.
    d = svar[f"/api/scan/{EAN}"].json()
    assert len(d["allergens"]) == len(m.RULES.allergens) and not d["personer"] and not d["gentjek"] and d["profile"] is None and not d["nyt_saet"]
    for s in ("/api/profiles", "/api/personer", "/api/kopi", "/api/queue", "/api/nye-allergier", "/api/auth/users"):
        assert svar[s].status_code == 401, s
