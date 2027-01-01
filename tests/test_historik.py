"""Hvem svarede hvad (0.61.0). Loggen fortæller; den afgør aldrig noget."""
import datetime as dt

import pytest
from sqlalchemy import delete, select

import app.main as m
from app.db import SessionLocal
from app.models import Svarlog, Verdict

from test_gentjek import EAN, _bed, som  # noqa: F401


@pytest.fixture(autouse=True)
def _tom():
    def ryd():
        with SessionLocal() as db:
            db.execute(delete(Svarlog))
            db.commit()
    m.init_db()
    ryd()
    yield
    ryd()


def _hist(c):
    r = c.get(f"/api/products/{EAN}/historik")
    assert r.status_code == 200
    return r.json()["historik"]


def _svar(c, verdicts, **mere):
    r = c.post(f"/api/products/{EAN}/confirm", json={"verdicts": verdicts, **mere})
    assert r.status_code == 200, r.text


def test_en_rettelse_viser_foer_og_efter_og_hvem(som):  # noqa: F811
    _svar(som["far"], {**som["alt"], "maelkeprotein": "contains"})
    h = _hist(som["dagplejer"])
    assert [r["af"] for r in h] == ["far", "mor"]
    assert h[0]["aendringer"] == [{"navn": m.RULES.allergens["maelkeprotein"]["meta"]["name_da"], "foer": "free", "efter": "contains"}]
    assert len(h[1]["aendringer"]) == len(som["alt"]) and {a["foer"] for a in h[1]["aendringer"]} == {None}


def test_kun_med_login(som):  # noqa: F811
    assert som["anonym"].get(f"/api/products/{EAN}/historik").status_code == 401


def test_samme_svar_igen_er_ikke_en_rettelse(som):  # noqa: F811
    _svar(som["far"], som["alt"])
    h = _hist(som["mor"])
    assert (h[0]["art"], h[0]["af"], h[0]["aendringer"]) == ("igen", "far", [])


def test_svar_fra_foer_loggen_bevares_naar_de_rettes(som):  # noqa: F811
    gammel = dt.datetime(2026, 12, 1, 8, 0)
    with SessionLocal() as db:
        db.execute(delete(Svarlog))
        for v in db.scalars(select(Verdict).where(Verdict.product_ean == EAN)):
            v.decided_at, v.decided_by = gammel, "farmor"
        db.commit()
    assert [r["af"] for r in _hist(som["mor"])] == ["farmor"]
    _svar(som["far"], {**som["alt"], "maelkeprotein": "contains"})
    h = _hist(som["mor"])
    assert [r["af"] for r in h] == ["far", "farmor"] and h[1]["at"].startswith("2026-12-01T08:00:00")
    assert h[0]["aendringer"][0]["foer"] == "free"


def test_gentjek_staar_der_ogsaa_efter_det_er_lukket(som):  # noqa: F811
    n = _bed(som["dagplejer"], "der står mælk").json()["gentjek"][0]["id"]
    assert som["mor"].delete(f"/api/products/{EAN}/gentjek?til={n}").status_code == 200
    h = _hist(som["mor"])
    assert [(r["art"], r["af"], r["tekst"]) for r in h[:2]] == [("gentjek_ok", "mor", None), ("gentjek", "dagplejer", "der står mælk")]


def test_et_gentjek_forsvinder_aldrig_uden_en_linje(som):  # noqa: F811
    _bed(som["dagplejer"])
    assert som["dagplejer"].delete(f"/api/products/{EAN}/gentjek?til=0").status_code == 200
    assert (_hist(som["mor"])[0]["art"], _hist(som["mor"])[0]["af"]) == ("gentjek_trukket", "dagplejer")
    n = _bed(som["dagplejer"]).json()["gentjek"][0]["id"]
    assert som["far"].post(f"/api/queue/{EAN}/fjern?til={n}").status_code == 200
    assert (_hist(som["mor"])[0]["art"], _hist(som["mor"])[0]["af"]) == ("gentjek_fjernet", "far")


def test_taget_tilbage_staar_som_intet_svar(som):  # noqa: F811
    _svar(som["mor"], {}, fortryd=["maelkeprotein"])
    assert [(a["foer"], a["efter"]) for a in _hist(som["mor"])[0]["aendringer"]] == [("free", None)]


def test_slettes_varen_gaar_loggen_med(som):  # noqa: F811
    assert som["mor"].delete(f"/api/products/{EAN}").status_code == 200
    with SessionLocal() as db:
        assert not db.scalars(select(Svarlog).where(Svarlog.product_ean == EAN)).all()
