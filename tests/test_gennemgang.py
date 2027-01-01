"""Det, gennemgangen nytårsnat fandt (0.73.0). Hver test er det, der skete i prøvekopien."""
import io
import pathlib
import re
import shutil
import threading

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete

import app.auth as auth
import app.main as m
from app.db import SessionLocal
from app.main import app
from app.models import ProductPhoto

from test_familier import to  # noqa: F401
from test_gentjek import EAN, NY, PW, som  # noqa: F401
from test_personer import M, hus  # noqa: F401

def _uden_billeder():
    with SessionLocal() as db:
        db.execute(delete(ProductPhoto).where(ProductPhoto.product_ean.in_((EAN, NY))))
        db.commit()


@pytest.fixture
def folk(som):  # noqa: F811
    """Som `som`, men billederne er væk, før den rydder op: varen kan ikke slettes, mens de er der."""
    yield som
    _uden_billeder()


ROD = pathlib.Path(__file__).resolve().parents[1]
MAKS = auth._vindue("203.0.113.7")[0]


def _jpg(farve="white", **v):
    b = io.BytesIO()
    Image.new("RGB", (600, 400), farve).save(b, "JPEG", **v)
    return {"image": ("x.jpg", b.getvalue(), "image/jpeg")}


def _forside(c, farve="white", **v):
    r = c.post(f"/api/products/{EAN}/foto?slags=front", files=_jpg(farve, **v))
    assert r.status_code == 200, r.text
    return r.json()["foto_id"]


def test_naboens_forside_skifter_ikke_billedet_paa_jeres_vare(to):  # noqa: F811
    egen = _forside(to["mor"], "green")
    nabo = _forside(to["nabo"], "red")
    f = to["mor"].get(f"/api/scan/{EAN}", params={"allergens": M}).json()["fotos"]["front"]
    assert f["id"] == egen and f"/front/{egen}" in f["url"]
    assert f["nr"] == nabo, "et billede, der kom imens, tæller stadig som uset"
    pixel = Image.open(io.BytesIO(to["mor"].get(f["url"]).content)).getpixel((50, 50))
    assert pixel[1] > pixel[0], "adressen skal vise det billede, der står"
    mini = next(v for v in to["mor"].get("/api/soeg", params={"allergens": M, "limit": 200}).json()["varer"] if v["ean"] == EAN)["mini_url"]
    assert str(egen) in mini
    # Naboen ser sit eget, og har man intet selv, ser man naboens.
    assert to["nabo"].get(f"/api/scan/{EAN}", params={"allergens": "aeg"}).json()["fotos"]["front"]["id"] == nabo
    assert to["mor"].delete(f"/api/products/{EAN}/foto/front/{egen}").status_code == 200
    assert to["mor"].get(f"/api/scan/{EAN}", params={"allergens": M}).json()["fotos"]["front"]["id"] == nabo
    # Jeres eget NYERE billede er stadig det nyeste.
    ny = _forside(to["mor"], "blue")
    assert to["mor"].get(f"/api/scan/{EAN}", params={"allergens": M}).json()["fotos"]["front"]["id"] == ny


def test_intet_svar_om_familien_maa_gemmes_undervejs(folk):  # noqa: F811
    for u in (f"/api/scan/{EAN}.css", "/api/profiles", "/api/queue", "/api/auth/users"):
        assert folk["mor"].get(u).headers.get("cache-control") == "no-store", u
    _forside(folk["mor"])
    assert "max-age" in folk["mor"].get(f"/api/products/{EAN}/foto/front").headers["cache-control"], "billeder må gerne"


def test_kald_fra_en_anden_side_afvises(som):  # noqa: F811
    c = som["mor"]
    for fra in ("https://anden.example.dk", "null"):
        assert c.post("/api/queue/gendan", headers={"Origin": fra}).status_code == 403
    assert c.post("/api/queue/gendan", headers={"Origin": "http://testserver"}).status_code == 200
    assert c.post("/api/queue/gendan").status_code == 200
    assert c.get("/api/profiles", headers={"Origin": "https://anden.example.dk"}).status_code == 200


def test_kommentaren_i_et_billede_foelger_ikke_med(folk):  # noqa: F811
    _forside(folk["mor"], comment=b"HEMMELIG")
    for u in ("", "?mini=1"):
        assert b"HEMMELIG" not in folk["mor"].get(f"/api/products/{EAN}/foto/front{u}").content


def test_disken_fyldes_ikke_helt_op(som, monkeypatch):  # noqa: F811
    monkeypatch.setattr(m.shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(10, 9, 1))
    r = som["mor"].post(f"/api/products/{EAN}/foto?slags=front", files=_jpg())
    assert r.status_code == 507 and "plads" in r.json()["detail"]


@pytest.fixture
def frisk():
    auth._FORSOEG.clear()
    yield
    auth._FORSOEG.clear()


def _login(ip, mail="ingen@example.dk", kode="forkert"):
    return TestClient(app).post("/api/auth/login", json={"email": mail, "password": kode}, headers={"CF-Connecting-IP": ip}).status_code


def test_mange_forsoeg_paa_een_gang_taelles(frisk):
    ud = []
    t = [threading.Thread(target=lambda: ud.append(_login("203.0.113.7"))) for _ in range(20)]
    [x.start() for x in t]
    [x.join() for x in t]
    assert ud.count(401) <= MAKS and ud.count(429) >= 20 - MAKS, ud


def test_et_helt_ipv6_net_er_een_afsender(frisk):
    ud = [_login(f"2001:db8:9:2::{i:x}") for i in range(1, MAKS + 3)]
    assert ud[-1] == 429 and _login("2001:db8:9:3::1") == 401


def test_et_rigtigt_login_nulstiller_stadig(som, frisk):  # noqa: F811
    for _ in range(3):
        assert [_login("203.0.113.9") for _ in range(MAKS - 1)] == [401] * (MAKS - 1)
        assert _login("203.0.113.9", "gentjek-mor@example.dk", PW) == 200


def test_en_fremmed_kan_ikke_optage_hele_soegningen(som, monkeypatch):  # noqa: F811
    monkeypatch.setattr(m, "_GAESTESOEG", threading.BoundedSemaphore(1))
    m._GAESTESOEG.acquire()
    q = {"allergens": M}
    assert TestClient(app).get("/api/soeg", params=q).status_code == 503
    assert som["mor"].get("/api/soeg", params=q).status_code == 200
    m._GAESTESOEG.release()
    assert TestClient(app).get("/api/soeg", params=q).status_code == 200


def test_repoet_siger_ikke_hvad_barnet_ikke_taaler():
    """Det er offentligt. Et eksempel på et allergen er i orden; en sætning om, at det er FAMILIENS, er ikke."""
    ord_ = r"mælk(?:eprotein)?|æg|jordbær|banan|tomat|kiwi|soja|fisk|sesam|nødder|hvede|gluten"
    liste = re.compile(rf"(?:{ord_})(?:,| og| eller)\s+(?:{ord_})(?:,| og| eller)\s+(?:{ord_})", re.I)
    ejer = re.compile(r"barnet tåler ikke|familiens rigtige|barnets allergensæt|bekræftet uden|de oprindelige|jeres eksisterende valg|jeres (?:fire )?allergener er", re.I)
    fund = []
    for f in [*ROD.glob("*.md"), *ROD.glob("docs/*.md"), *ROD.glob(".claude/**/*.md"), *ROD.glob("app/**/*.py"), *ROD.glob("tests/*.py")]:
        if f.name == pathlib.Path(__file__).name:
            continue
        for afsnit in re.split(r"\n\s*\n", f.read_text(encoding="utf-8")):
            if ejer.search(afsnit) and liste.search(re.sub(r"\s*\n\s*(?:#\s*)?", " ", afsnit)):
                fund.append((f.name, afsnit[:80]))
    assert not fund


def test_en_allergi_slaaet_til_paa_en_anden_telefon_siges(to):  # noqa: F811
    """Dagplejerens app stod åben, da mor slog den til. Uden det her blev varen ved med at være grøn."""
    c, gammelt = to["dagplejer"], {"allergens": M}
    assert c.get(f"/api/scan/{EAN}", params=gammelt).json()["nyt_saet"] is False
    assert c.get("/api/soeg", params=gammelt).json()["nyt_saet"] is False
    profil = to["mor"].get("/api/profiles").json()[0]["id"]
    for til in (True, False):
        assert to["mor"].post(f"/api/profiles/{profil}/allergens", json={"slug": "banan", "active": til}).status_code == 200
        assert c.get(f"/api/scan/{EAN}", params=gammelt).json()["nyt_saet"] is til
        assert c.get("/api/soeg", params=gammelt).json()["nyt_saet"] is til
        assert c.get(f"/api/scan/{EAN}", params={"allergens": f"{M},banan"}).json()["nyt_saet"] is False, "mere end nødvendigt er i orden"
        assert TestClient(app).get(f"/api/scan/{EAN}", params=gammelt).json()["nyt_saet"] is False, "en fremmed får intet at vide om det"
