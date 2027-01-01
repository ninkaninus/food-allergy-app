"""
Fundet ved den natlige gennemgang før 0.29.1: ting, der ikke er en forkert
dom, men gør, at familien slet intet svar får.
"""
import asyncio
import io
import pathlib
import subprocess

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.exc import IntegrityError

import app.main as m
from app import off
from app.auth import hash_password
from app.db import SessionLocal, default_household, engine, init_db
from app.models import Product, ProductIngredient, User

ROD = pathlib.Path(__file__).resolve().parents[1]
EAN = "5700000000949"
PW = "korrekt-hest-batteri-haefteklamme"


@pytest.fixture
def c():
    init_db()
    with SessionLocal() as db:
        if not db.query(User).filter(User.email == "drift@example.dk").count():
            db.add(User(household_id=default_household(db).id, email="drift@example.dk",
                        name="D", password_hash=hash_password(PW), role="contributor"))
            db.commit()
    yield TestClient(m.app)
    with SessionLocal() as db:
        db.query(ProductIngredient).filter(ProductIngredient.product_ean == EAN).delete()
        db.query(Product).filter(Product.ean == EAN).delete()
        db.commit()


def _svar(**mere):
    return off.Lookup(**{**dict(found=True, error=None, name="X", brand=None, quantity=None,
                                image_url=None, ingredients_text="Majs", ingredients_lang="da",
                                ingredients=[], off_allergen_tags=[], off_trace_tags=[]), **mere})


def test_databasen_er_fri_mens_der_ventes_paa_off(c, monkeypatch):
    """30 opslag på én gang fra en fremmed stoppede hele appen i 45 sekunder."""
    i_brug = []

    async def hent(ean, timeout=8.0):
        i_brug.append(engine.pool.checkedout())
        return _svar()

    foer = engine.pool.checkedout()
    monkeypatch.setattr(m.off, "fetch_product", hent)
    assert c.get(f"/api/scan/{EAN}?allergens=aeg").status_code == 200
    assert i_brug == [foer]


def test_underlige_ingredienser_kan_gemmes_og_findes():
    """Bredderne håndhæves ikke af SQLite, så de tjekkes her."""
    from app import ingredients as ix

    init_db()
    with SessionLocal() as db:
        db.add(Product(ean=EAN, source="off"))
        db.flush()
        lang = "majs " * 80 + "jordbær"
        ix.index_product(db, EAN, [{"id": "x" * 400 + ":y", "text": "t" * 900}, {"id": 7, "text": 7},
                                   {"id": "en:a", "text": "nul\x00tegn"}], [], None)
        for r in db.query(ix.Ingredient).join(ProductIngredient).filter(ProductIngredient.product_ean == EAN):
            assert len(r.key) <= 200 and len(r.label) <= 300 and len(r.tag or "") <= 200
            assert len(r.lang or "") <= 8 and "\x00" not in r.label + r.key
        ix.index_product(db, EAN, None, [], lang)
        ord_ = [r.label for r in db.query(ix.Ingredient).join(ProductIngredient).filter(
            ProductIngredient.product_ean == EAN)]
        assert any("jordbær" in o for o in ord_) and all(len(o) <= 200 for o in ord_)
        db.rollback()


def test_to_scanner_den_samme_nye_vare(c, monkeypatch):
    aegte, kald = m._ensure_product, []

    async def sammenstoed(db, ean, refresh=False):
        kald.append(refresh)
        if len(kald) == 1:
            with SessionLocal() as anden:
                anden.add(Product(ean=EAN, name="Den anden kom først", source="off",
                                  ingredients_text="Majs", fetched_at=m.now().replace(tzinfo=None)))
                anden.commit()
            raise IntegrityError("insert", {}, Exception("duplicate key"))
        return await aegte(db, ean, refresh)

    monkeypatch.setattr(m, "_ensure_product", sammenstoed)
    d = c.get(f"/api/scan/{EAN}?allergens=aeg")
    assert d.status_code == 200 and d.json()["product"]["name"] == "Den anden kom først"


def test_nyt_forsoeg_husker_at_der_blev_bedt_om_friske_data(c, monkeypatch):
    kald = []

    async def sammenstoed(db, ean, refresh=False):
        kald.append(refresh)
        if len(kald) == 1:
            raise IntegrityError("insert", {}, Exception("duplicate key"))
        return None, "off_miss"

    monkeypatch.setattr(m, "_ensure_product", sammenstoed)
    c.post("/api/auth/login", json={"email": "drift@example.dk", "password": PW})
    c.get(f"/api/scan/{EAN}?allergens=aeg&refresh=true")
    assert kald == [True, True], "ellers kunne et svar uden den nye advarsel komme fra cachen"


def _off_siger(monkeypatch, **svar):
    aegte = httpx.AsyncClient

    def klient(**kw):
        return aegte(transport=httpx.MockTransport(lambda r: httpx.Response(200, **svar)), **kw)

    monkeypatch.setattr(off.httpx, "AsyncClient", klient)
    # conftest bytter fetch_product ud; her skal den rigtige køre.
    import importlib
    import sys
    spec = importlib.util.spec_from_file_location("off_aegte", off.__file__, submodule_search_locations=None)
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "app"
    sys.modules["off_aegte"] = mod
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod.httpx, "AsyncClient", klient)
    return asyncio.run(mod.fetch_product(EAN))


def test_underlige_data_fra_off_goer_ikke_varen_uaabnelig(monkeypatch):
    d = _off_siger(monkeypatch, json={"status": 1, "product": {
        "product_name": "N" * 900, "brands": "B" * 900, "quantity": "Q" * 900,
        "ingredients_text_da": "Majs, skummetm\x00ælk", "ingredients": "ikke en liste",
        "allergens_tags": ["en:milk", 7, None], "traces_tags": "en:eggs"}})
    assert (len(d["name"]), len(d["brand"]), len(d["quantity"])) == (400, 200, 80)
    assert d["ingredients_text"] == "Majs, skummetmælk", "et nul-tegn må ikke dele ordet"
    assert d["ingredients"] == [] and d["off_trace_tags"] == ["en:eggs"], "én streng er stadig en advarsel"
    assert d["off_allergen_tags"] == ["en:milk"]


@pytest.mark.parametrize("svar", [{"text": "<html>nede</html>"}, {"json": ["x"]}])
def test_en_fejlside_fra_off_er_ikke_findes_ikke(monkeypatch, svar):
    d = _off_siger(monkeypatch, **svar)
    assert not d["found"] and d["error"]


def test_for_lang_stregkode_afvises(c):
    assert c.get(f"/api/scan/{'5' * 21}?allergens=aeg").status_code == 400


def test_stor_upload_afvises_foer_den_laeses(c):
    r = c.post("/api/ocr", content=b"x", headers={
        "content-type": "multipart/form-data; boundary=x", "content-length": str(150 * 2**20)})
    assert r.status_code == 413


def test_et_foto_paa_tredive_mb_slipper_forbi_vagten(c):
    r = c.post(f"/api/products/{EAN}/foto", files={"image": ("x.jpg", b"0" * (29 * 2**20), "image/jpeg")})
    assert r.status_code == 401, "skal nå frem til login-tjekket"


def test_billede_der_pakker_sig_ud_til_en_gb_afvises(c):
    b = io.BytesIO()
    Image.new("L", (9000, 9000)).save(b, "PNG")
    assert c.post("/api/auth/login", json={"email": "drift@example.dk", "password": PW}).status_code == 200
    for sti in (f"/api/products/{EAN}/foto", "/api/ocr"):
        assert c.post(sti, files={"image": ("x.png", b.getvalue(), "image/png")}).status_code == 413, sti


def test_headere_og_range(c):
    r = c.get("/", headers={"range": "bytes=0-1," + ",".join(f"{i}-{i}" for i in range(2, 900))})
    assert r.status_code == 200, "mange stykker ignoreres"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_forsiden_hentes_kun_igen_naar_den_er_aendret(c):
    r = c.get("/")
    for etag in (r.headers["etag"], "W/" + r.headers["etag"]):
        igen = c.get("/", headers={"if-none-match": etag})
        assert igen.status_code == 304 and not igen.content
        assert igen.headers["cache-control"] == "no-cache"
    assert c.get("/", headers={"if-none-match": '"en-anden"'}).status_code == 200


def test_ukendt_mail_koster_samme_arbejde_som_en_kendt(c, monkeypatch):
    kald = []
    aegte = m.verify_password
    monkeypatch.setattr(m, "verify_password", lambda h, p: kald.append(1) or aegte(h, p))
    assert c.post("/api/auth/login", json={"email": "findes-ikke@example.dk", "password": "x"}).status_code == 401
    assert kald == [1]


# --- deploy-agenten: en fejlet udgivelse må ikke tage appen ned hvert 5. minut

FAKE = """#!/bin/bash
echo "$(basename "$0") $*" >>"$LOG"
case "$(basename "$0") $*" in
  "git rev-parse --short"*) echo kort;;
  "git rev-parse"*) echo ny;;
  "docker compose up"*) if [ -n "$OP_FEJLER" ] && grep -q "sha-ny" "$REPO_DIR/.env"; then exit 1; fi;;
  *State.Running*) echo true;;
  *Health.Status*) grep -q "sha-ny" "$REPO_DIR/.env" && echo "${NY_STATUS:-unhealthy}" || echo "${GL_STATUS:-healthy}";;
esac
"""


def _agent(mappe, **miljoe):
    import os
    r = subprocess.run(["bash", str(ROD / "deploy/autodeploy.sh")], capture_output=True, text=True, env={
        **os.environ, "PATH": f"{mappe}/bin:{os.environ['PATH']}", "REPO_DIR": str(mappe), "LOG": f"{mappe}/log",
        "SECRETS_DIR": f"{mappe}/ingen", "HEALTH_TIMEOUT": "1", "IMAGE": "x", **miljoe})
    log = (mappe / "log").read_text()
    (mappe / "log").write_text("")
    return r, log.count("compose up")


def test_en_fejlet_udgivelse_proeves_ikke_hvert_femte_minut(tmp_path):
    (tmp_path / "bin").mkdir()
    for navn in ("git", "docker"):
        f = tmp_path / "bin" / navn
        f.write_text(FAKE)
        f.chmod(0o755)
    (tmp_path / ".deploy-state").write_text("gammel\n")
    (tmp_path / ".env").write_text("APP_IMAGE=x:sha-gammel\n")
    (tmp_path / "log").write_text("")

    r, op = _agent(tmp_path)
    assert op == 2 and r.returncode == 1, r.stdout + r.stderr      # ny op, og tilbage igen
    assert "sha-gammel" in (tmp_path / ".env").read_text()
    r, op = _agent(tmp_path)
    assert op == 0 and r.returncode == 0, "den gode version skal have lov at køre"
    # ... men er den gode også syg, er appen nede, og så hviles der ikke
    r, op = _agent(tmp_path, GL_STATUS="unhealthy")
    assert op == 2, r.stdout + r.stderr
    r, op = _agent(tmp_path)
    assert op == 0

    import os
    gammel = (tmp_path / ".deploy-failed").stat().st_mtime - 7 * 3600
    os.utime(tmp_path / ".deploy-failed", (gammel, gammel))
    r, op = _agent(tmp_path, NY_STATUS="healthy")
    assert op == 1 and (tmp_path / ".deploy-state").read_text().strip() == "ny", r.stdout + r.stderr
    assert not (tmp_path / ".deploy-failed").exists()


def test_mange_langsomme_opslag_tager_ikke_familiens_pladser(c, monkeypatch):
    pladser = m._OPSLAG[False]
    for _ in range(10):
        assert pladser.acquire(blocking=False)
    try:
        d = c.get(f"/api/scan/{EAN}?allergens=aeg").json()
        assert d["result"] == "error" and "Prøv igen" in d["message"], "ikke »findes ikke«"
        c.post("/api/auth/login", json={"email": "drift@example.dk", "password": PW})
        assert c.get(f"/api/scan/{EAN}?allergens=aeg").json()["result"] != "error"
    finally:
        for _ in range(10):
            pladser.release()


def test_et_haengende_navneopslag_holder_ikke_paa_traaden(c, monkeypatch):
    """Svarer DNS ikke, giver opslaget op efter sin egen frist. Tråden skal med."""
    import asyncio
    import threading
    import time
    slip = threading.Event()

    async def haenger(ean, timeout=8.0):
        asyncio.get_running_loop().run_in_executor(None, slip.wait, 20)     # som getaddrinfo
        await asyncio.sleep(0)
        return {"found": False, "error": "netværksfejl"}

    monkeypatch.setattr(m.off, "fetch_product", haenger)
    t = time.monotonic()
    try:
        assert c.get(f"/api/scan/{EAN}?allergens=aeg").json()["result"] == "error"
        assert time.monotonic() - t < 5
    finally:
        slip.set()


def test_pladsen_gives_tilbage_ogsaa_naar_opslaget_fejler(c, monkeypatch):
    async def braser(ean, timeout=8.0):
        raise RuntimeError("uventet")

    monkeypatch.setattr(m.off, "fetch_product", braser)
    for _ in range(12):
        with pytest.raises(RuntimeError):
            c.get(f"/api/scan/{EAN}?allergens=aeg")
    assert m._OPSLAG[False].acquire(blocking=False)
    m._OPSLAG[False].release()


def test_ingen_rute_roerer_databasen_paa_den_faelles_loekke():
    """
    En `async def`-rute kører på den løkke, alle deler. Venter den dér på en række, en
    anden har låst, kan den anden aldrig slippe låsen, og HELE appen står stille.
    Det skete på Postgres; SQLite har ikke den slags låse, så ingen anden test ser det.
    """
    import inspect

    def bruger_databasen(dep):
        return dep.call is m.get_session or any(map(bruger_databasen, dep.dependencies))

    ruter = [r for r in m.app.routes if hasattr(r, "dependant") and bruger_databasen(r.dependant)]
    assert len(ruter) > 20
    assert [r.path for r in ruter if inspect.iscoroutinefunction(r.endpoint)] == []


def test_forbindelsen_slippes_foer_svaret_sendes(c):
    """
    Siden FastAPI 0.118 lukkes en `Depends` med `yield` først, når svaret ER sendt. Et
    billede kan hentes uden login og fylde fire megabyte, så tolv langsomme telefoner
    kunne holde alle ti forbindelser, og så svarede appen ingen.
    """
    from app.db import get_session

    def brug(dep):
        if dep.call is get_session:
            yield dep
        for d in dep.dependencies:
            yield from brug(d)

    fundet = [(r.path, d.scope) for r in m.app.routes if hasattr(r, "dependant") for d in brug(r.dependant)]
    assert len(fundet) > 60 and {s for _, s in fundet} == {"function"}, [x for x in fundet if x[1] != "function"]


def test_en_langsom_laeser_holder_ingen_forbindelse(c, monkeypatch):
    """Det samme set udefra: er forbindelsen lukket, når det første af svaret sendes?"""
    import asyncio
    import sqlalchemy.orm as orm
    aabne, set_ = set(), []
    aegte_init, aegte_luk = orm.Session.__init__, orm.Session.close
    monkeypatch.setattr(orm.Session, "__init__", lambda s, *a, **k: (aegte_init(s, *a, **k), aabne.add(id(s)))[0])
    monkeypatch.setattr(orm.Session, "close", lambda s: (aegte_luk(s), aabne.discard(id(s)))[0])

    async def kald():
        async def modtag():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(b):
            if b["type"] == "http.response.start":
                set_.append((b["status"], len(aabne)))

        await m.app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
                     "path": "/api/attribution", "raw_path": b"/api/attribution", "query_string": b"", "root_path": "",
                     "headers": [], "client": ("127.0.0.1", 1), "server": ("x", 80)}, modtag, send)

    asyncio.run(kald())
    assert set_ == [(200, 0)]


def test_kan_containerne_slet_ikke_starte_proeves_der_heller_ikke_igen(tmp_path):
    """`docker compose up` fejler, fx fordi databasen ikke kan starte. Før blev det ikke
    husket, og så blev databasen stoppet hvert femte minut (0.44.1)."""
    (tmp_path / "bin").mkdir()
    for navn in ("git", "docker"):
        f = tmp_path / "bin" / navn
        f.write_text(FAKE)
        f.chmod(0o755)
    (tmp_path / ".deploy-state").write_text("gammel\n")
    (tmp_path / ".env").write_text("APP_IMAGE=x:sha-gammel\n")
    (tmp_path / "log").write_text("")
    r, op = _agent(tmp_path, OP_FEJLER="1")
    assert op == 2 and r.returncode == 1 and "sha-gammel" in (tmp_path / ".env").read_text(), r.stdout + r.stderr
    for _ in range(3):
        r, op = _agent(tmp_path, OP_FEJLER="1")
        assert op == 0 and r.returncode == 0, r.stdout + r.stderr
