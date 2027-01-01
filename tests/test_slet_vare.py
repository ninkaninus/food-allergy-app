"""
0.28.0: en admin kan slette en vare, der ikke laves mere — og et gemt billede
kan læses uden at blive sendt igen.
"""
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select

import app.main as m
from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.models import Product, ProductIngredient, ProductPhoto, ReviewItem, User, Verdict

PW = "korrekt-hest-batteri-haefteklamme"
EAN, NABO = "5700000000918", "5700000000925"
TABELLER = (ProductPhoto, Verdict, ReviewItem, ProductIngredient, Product)


def _jpeg():
    b = io.BytesIO()
    Image.new("RGB", (900, 700), "white").save(b, "JPEG")
    return b.getvalue()


def _antal(ean):
    with SessionLocal() as db:
        return {t.__tablename__: db.scalar(select(func.count()).select_from(t).where(
            (t.ean if t is Product else t.product_ean) == ean)) for t in TABELLER}


@pytest.fixture
def som():
    init_db()
    ud = {"anonym": TestClient(m.app)}
    with SessionLocal() as db:
        for rolle in ("contributor", "curator", "admin"):
            mail = f"slet-{rolle}@example.dk"
            if not db.scalar(select(User).where(User.email == mail)):
                db.add(User(household_id=default_household(db).id, email=mail, name=rolle,
                            password_hash=hash_password(PW), role=rolle))
        db.commit()
    for rolle in ("contributor", "curator", "admin"):
        ud[rolle] = TestClient(m.app)
        assert ud[rolle].post("/api/auth/login", json={
            "email": f"slet-{rolle}@example.dk", "password": PW}).status_code == 200
    for ean in (EAN, NABO):
        assert ud["admin"].post(f"/api/products/{ean}/foto?slags=deklaration",
                                files={"image": ("d.jpg", _jpeg(), "image/jpeg")}).status_code == 200
        assert ud["admin"].post(f"/api/products/{ean}/confirm", json={
            "verdicts": {"maelkeprotein": "free"}, "ingredients_text": "Majs, vand, salt"}).status_code == 200
        with SessionLocal() as db:
            m._queue(db, default_household(db).id, ean, "not_found")
            db.commit()
    yield ud
    for ean in (EAN, NABO):
        ud["admin"].delete(f"/api/products/{ean}")


def _filer(ean):
    return sorted(p.name for p in m._billedmappe().iterdir() if ean in p.name)


def test_admin_sletter_alt_om_varen_og_kun_den(som):
    foer = _antal(NABO)
    assert all(_antal(EAN).values()) and len(_filer(EAN)) == 2
    assert som["admin"].delete(f"/api/products/{EAN}").status_code == 200
    assert not any(_antal(EAN).values()), _antal(EAN)
    assert _filer(EAN) == []
    assert _antal(NABO) == foer and len(_filer(NABO)) == 2
    assert som["admin"].delete(f"/api/products/{EAN}").status_code == 404


@pytest.mark.parametrize("rolle,kode", [("anonym", 401), ("contributor", 403), ("curator", 403)])
def test_kun_admin_maa_slette(som, rolle, kode):
    assert som[rolle].delete(f"/api/products/{EAN}").status_code == kode
    assert all(_antal(EAN).values())


def test_en_slettet_vare_begynder_forfra_og_er_ikke_groen(som):
    sti = f"/api/scan/{EAN}?allergens=maelkeprotein"
    assert som["admin"].get(sti).json()["result"] == "safe"
    som["admin"].delete(f"/api/products/{EAN}")
    assert som["admin"].get(sti).json()["result"] != "safe"


def _foto_id(c):
    return c.get(f"/api/products/{EAN}/fotos").json()["alle"]["deklaration"][0]["id"]


def test_gemt_foto_laeses_uden_at_blive_sendt_igen(som, monkeypatch):
    import app.ocr_klient as k

    set_ = []
    k.laest_fil(next(p for p in m._billedmappe().iterdir()
                     if EAN in p.name and "_mini" not in p.name and p.suffix == ".jpg")).unlink(missing_ok=True)
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: set_.append(data) or {
        "ok": True, "engine": "rapidocr", "confidence": 97, "text": "mel, skummetmælk"})
    sti = f"/api/products/{EAN}/foto/deklaration/{_foto_id(som['admin'])}/laes"
    assert som["anonym"].post(sti).status_code == 401
    d = som["contributor"].post(sti).json()
    assert {a["slug"]: a["state"] for a in d["allergens"]}["maelkeprotein"] == "contains"
    assert Image.open(io.BytesIO(set_[0])).size == (900, 700)
    assert som["admin"].post(sti.replace(EAN, NABO)).status_code == 404, "billedet er af en anden vare"


def test_allergen_uden_for_udklippet_siges_for_sig(som, monkeypatch):
    """
    0.30.0: på et rigtigt foto var linjerne læst bagfra, så »jordgubb/jordbær«
    stod FØR »Ingredienser:« og blev klippet væk. Hele teksten læses nu også,
    men et fund dér er ikke et fund i listen: det kan være en opskrift.
    """
    import app.ocr_klient as k

    laest = {
        "bagfra": "socker/sukker, jordgubb/jordbaer [1%]\nINGREDIENSER: vatten/vand, sojabønner, salt\n"
                  "Næringsindhold pr. 100 g",
        "opskrift": "Nyd kiksene med ost eller smør.\nIngredienser: majsmel, vand, salt\nNæringsindhold",
        "i listen": "Ingredienser: majsmel, jordbær, salt\nServeres med jordbær.",
        "kultur": "Soja, yoghurtkultur, vegansk mayonnaise.\nIngredienser: majsmel, vand, salt\nNæringsindhold",
        "kultur i listen": "Sojagurt\nIngredienser: vand, sojabønner, yoghurtkultur\nNæringsindhold",
        "gæt": "Se datomærkningen på låget.\nIngredienser: majsmel, vand\nNæringsindhold",
    }
    sti = f"/api/products/{EAN}/foto/deklaration/{_foto_id(som['admin'])}/laes"
    svar = {}
    for navn, tekst in laest.items():
        monkeypatch.setattr(k, "_svar", lambda foto, t=tekst: {
            "ok": True, "text": t, "confidence": 97.0, "engine": "rapidocr"})
        svar[navn] = {a["slug"]: a for a in som["contributor"].post(sti).json()["allergens"]}

    j = svar["bagfra"]["jordbaer"]
    assert j["state"] != "contains", "ikke et fund i listen, så knappen sættes ikke"
    assert "jordgubb" in j["uden_for"]
    assert svar["bagfra"]["maelkeprotein"]["uden_for"] is None
    assert "ost" in svar["opskrift"]["maelkeprotein"]["uden_for"]
    assert svar["i listen"]["jordbaer"]["state"] == "contains"
    assert svar["i listen"]["jordbaer"]["uden_for"] is None, "står det i listen, siges det kun dér"
    # Gul i listen må ikke blive til tavshed uden for den (0.34.0).
    assert "yoghurtkultur" in svar["kultur"]["maelkeprotein"]["uden_for"]
    assert "vegansk mayonnaise" in svar["kultur"]["aeg"]["uden_for"]
    i_listen = svar["kultur i listen"]["maelkeprotein"]
    assert (i_listen["state"], i_listen["uden_for"]) == ("trace_risk", None), "siges kun ét sted"
    # Hele pakketeksten gættes der ikke på: »datomærkningen« er ikke mælk.
    assert all(a["uden_for"] is None for a in svar["gæt"].values())


def test_en_groen_vare_giver_off_fuld_tid_til_at_svare(som, monkeypatch):
    """Et langsomt svar kan være det, der nævner mælk. Et kort loft for kendte
    varer lod dem stå grønne; det blev fanget i gennemgangen af 0.28.0."""
    async def langsom(ean, timeout=8.0):
        if timeout < 8:
            return m.off.Lookup(found=False, error="for langsom")
        return m.off.Lookup(found=True, error=None, ean=ean, name="X", brand=None, quantity=None,
                            image_url=None, ingredients_text="Majs, skummetmælkspulver",
                            ingredients_lang="da", ingredients=[], off_allergen_tags=["en:milk"],
                            off_trace_tags=[])

    monkeypatch.setattr(m.off, "fetch_product", langsom)
    d = som["admin"].get(f"/api/scan/{EAN}?allergens=maelkeprotein").json()
    assert d["result"] == "unsafe"


def test_stregkodelaeseren_bliver_paa_telefonen(som):
    v = som["anonym"].get("/static/vendor/zxing/zxing_reader.wasm?v=2.2.4")
    assert "immutable" in v.headers["cache-control"]
    # Uden version i adressen må den ikke sidde fast i et år.
    for sti in ("/static/vendor/zxing/zxing_reader.wasm", "/static/icon.svg?v=1", "/"):
        assert "immutable" not in som["anonym"].get(sti).headers.get("cache-control", "")
