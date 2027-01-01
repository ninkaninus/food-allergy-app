"""Et svar kan tages tilbage (0.45.0). Før blev et grønt svar stående, selv om det var
trykket væk og gemt: siden sendte kun det, der VAR svaret."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import app.main as m
from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.models import Profile, User

PW, EAN, SAET = "korrekt-hest-batteri-haefteklamme", "5700000000918", "maelkeprotein,aeg"


@pytest.fixture
def som():
    init_db()
    ud = {}
    with SessionLocal() as db:
        hh = default_household(db).id
        for navn, rolle in (("mor", "admin"), ("dagplejer", "contributor")):
            if db.scalar(select(User).where(User.email == f"fortryd-{navn}@example.dk")) is None:
                db.add(User(household_id=hh, email=f"fortryd-{navn}@example.dk", name=navn, password_hash=hash_password(PW), role=rolle))
        db.commit()
        profil = db.scalar(select(Profile.id).where(Profile.household_id == hh))
    for navn in ("mor", "dagplejer"):
        ud[navn] = TestClient(m.app)
        assert ud[navn].post("/api/auth/login", json={"email": f"fortryd-{navn}@example.dk", "password": PW}).status_code == 200
    foer = {a["slug"]: a["active"] for a in ud["mor"].get("/api/profiles").json()[0]["allergens"]}
    for s in foer:
        ud["mor"].post(f"/api/profiles/{profil}/allergens", json={"slug": s, "active": s in SAET.split(",")})
    ud["mor"].post(f"/api/products/{EAN}/navn", json={"name": "Majs"})
    assert _gem(ud["mor"], {"maelkeprotein": "free", "aeg": "free"}).status_code == 200
    yield ud
    for s, til in foer.items():
        ud["mor"].post(f"/api/profiles/{profil}/allergens", json={"slug": s, "active": til})
    ud["mor"].delete(f"/api/products/{EAN}")


def _gem(c, domme, **mere):
    return c.post(f"/api/products/{EAN}/confirm", json={"verdicts": domme, "ingredients_text": "Majs, vand", **mere})


def _dom(c):
    d = c.get(f"/api/scan/{EAN}?allergens={SAET}").json()
    return d["result"], {a["slug"]: (a["state"], a["basis"]) for a in d["allergens"]}


def _paa_listen(c):
    return EAN in [v["ean"] for v in c.get("/api/queue").json()]


def test_et_svar_der_tages_tilbage_goer_varen_ubesvaret(som):
    assert _dom(som["mor"])[0] == "safe" and not _paa_listen(som["mor"])
    assert _gem(som["mor"], {"aeg": "free"}, fortryd=["maelkeprotein"]).status_code == 200
    res, a = _dom(som["mor"])
    assert res == "unverified" and a["maelkeprotein"][1] != "manual" and a["aeg"] == ("free", "manual")
    assert _paa_listen(som["mor"]) and _dom(som["dagplejer"])[0] == "unverified"


def test_ogsaa_naar_det_er_det_eneste_der_sker(som):
    assert _gem(som["mor"], {}, fortryd=["maelkeprotein", "aeg"]).status_code == 200
    assert _dom(som["mor"])[0] == "unverified" and _paa_listen(som["mor"])


def test_et_nyt_svar_vinder_over_at_tage_det_gamle_tilbage(som):
    _gem(som["mor"], {"maelkeprotein": "contains", "aeg": "free"}, fortryd=["maelkeprotein"])
    assert _dom(som["mor"])[0] == "unsafe"


def test_uden_at_fortryde_bliver_svarene_staaende(som):
    """En gammel side sender ikke feltet, og en, der kun retter teksten, mener ikke noget om svarene."""
    _gem(som["mor"], {"aeg": "free"})
    assert _dom(som["mor"])[0] == "safe"


def test_dagplejeren_kan_ikke_tage_noget_tilbage(som):
    assert _gem(som["dagplejer"], {}, fortryd=["maelkeprotein"]).status_code == 403
    assert _dom(som["mor"])[0] == "safe"


def test_ukendte_allergener_goer_ingen_forskel(som):
    assert _gem(som["mor"], {}, fortryd=["findes-ikke"]).status_code == 200
    assert _dom(som["mor"])[0] == "safe" and not _paa_listen(som["mor"])


@pytest.mark.parametrize("imens,ventet", [({"fortryd": ["maelkeprotein"]}, "unverified"), ({"verdicts": {"maelkeprotein": "contains"}}, "unsafe")])
def test_en_anden_foraelders_aabne_panel_goer_den_ikke_groen_igen(som, imens, ventet):
    """Panelet sender alle svar med tilbage, også dem, ingen har rørt."""
    stod = {"maelkeprotein": "free", "aeg": "free"}
    _gem(som["mor"], imens.get("verdicts", {}), fortryd=imens.get("fortryd", []))
    assert _gem(som["mor"], stod, stod=stod).status_code == 200
    assert _dom(som["mor"])[0] == ventet and _paa_listen(som["mor"]) is (ventet == "unverified")


def test_et_nyt_svar_efter_at_det_er_taget_tilbage_gaelder(som):
    _gem(som["mor"], {}, fortryd=["maelkeprotein"])
    assert _gem(som["mor"], {"maelkeprotein": "free", "aeg": "free"}, stod={"aeg": "free"}).status_code == 200
    assert _dom(som["mor"])[0] == "safe" and not _paa_listen(som["mor"])
