"""Et billede, der er nyere end svaret »fri«, nævner allergenet: gul, til et menneske har svaret igen (0.74.0)."""
import datetime as dt

import pytest
from sqlalchemy import select, update

import app.main as m
from app import ocr_klient
from app.db import SessionLocal, default_household
from app.models import Allergen, Product, ProductPhoto, ReviewItem, Verdict

from test_flertal import mange  # noqa: F401
from test_gentjek import EAN, som  # noqa: F401
from test_personer import hus  # noqa: F401

STI = f"/api/scan/{EAN}?allergens=maelkeprotein,aeg"


@pytest.fixture
def billede(monkeypatch):
    """billede(tekst, minutter efter svaret): læg et billede ind, der er læst sådan."""
    tekster, ider = {}, []
    monkeypatch.setattr(ocr_klient, "gemt_laesning", lambda f: ("læst", {"text": tekster[f.name], "raw": ""}) if tekster.get(f.name) else ("venter", None))

    def laeg(tekst, minutter=1):
        navn = f"prøve-{len(ider)}.jpg"
        tekster[navn] = tekst
        with SessionLocal() as db:
            f = ProductPhoto(product_ean=EAN, slags="deklaration", fil=navn, bredde=1, hoejde=1, household_id=default_household(db).id,
                             taget_at=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(minutes=minutter))
            db.add(f)
            db.commit()
            ider.append(f.id)
        return lambda t: tekster.__setitem__(navn, t)
    yield laeg
    with SessionLocal() as db:
        for i in ider:
            if f := db.get(ProductPhoto, i):
                db.delete(f)
        db.commit()


def _overalt(c):
    """Varen, »Find vare« og telefonens kopi skal sige det samme."""
    d = c.get(STI).json()
    liste = next(v for v in c.get("/api/soeg?allergens=maelkeprotein,aeg&q=kiks").json()["varer"] if v["ean"] == EAN)
    assert liste["status"] == d["result"], "listen og varen skal sige det samme"
    return d["result"], {a["slug"]: a["basis"] for a in d["allergens"]}, liste


def test_groen_bliver_gul_og_et_nyt_svar_goer_den_groen_igen(som, billede):  # noqa: F811
    mor = som["mor"]
    assert _overalt(mor)[0] == "safe"
    billede("Majs, sødmælk", -1)
    assert _overalt(mor)[0] == "safe", "billedet er ældre end svaret"
    billede("Majs, sødmælk")
    for c in (mor, som["dagplejer"], som["anonym"]):
        farve, basis, liste = _overalt(c)
        assert (farve, basis["maelkeprotein"], basis["aeg"]) == ("caution", "nyt_billede", "manual") and liste["spor"] == ["Mælkeprotein"]
    kopi = next(v for v in mor.get("/api/kopi").json()["varer"] if v["ean"] == EAN)
    assert kopi["status"] == "caution"
    v = next(v for v in mor.get("/api/queue").json() if v["ean"] == EAN)
    assert v["mangler"] == "nyt_foto" and v["kan_goeres_nu"]
    with SessionLocal() as db:      # tiden går, og så svarer hun igen
        db.execute(update(ProductPhoto).where(ProductPhoto.product_ean == EAN).values(taget_at=m.now().replace(tzinfo=None) - dt.timedelta(seconds=1)))
        db.commit()
    assert mor.post(f"/api/products/{EAN}/confirm", json={"verdicts": {"maelkeprotein": "free", "aeg": "free"}, "stod": {"aeg": "free"}}).json()["result"] != "caution"
    assert _overalt(mor)[0] == "safe"
    assert all(v["ean"] != EAN for v in mor.get("/api/queue").json())


def test_svarer_hun_kun_paa_noget_andet_er_den_stadig_gul(som, billede):  # noqa: F811
    billede("Majs, sødmælk", -1)
    with SessionLocal() as db:
        db.execute(update(Verdict).where(Verdict.product_ean == EAN).values(decided_at=dt.datetime(2026, 1, 1)))
        db.commit()
    assert som["mor"].post(f"/api/products/{EAN}/confirm", json={"verdicts": {"aeg": "free"}}).status_code == 200
    assert _overalt(som["mor"])[0] == "caution"
    assert any(v["ean"] == EAN for v in som["mor"].get("/api/queue").json()), "varen må ikke forsvinde fra listen på et halvt svar"


@pytest.mark.parametrize("tekst", ["Majs, salt", "Kokosmælk, majs", None])
def test_naevner_billedet_intet_eller_er_det_ulaest_gaelder_svaret(som, billede, tekst):  # noqa: F811
    billede(tekst)
    assert _overalt(som["mor"])[0] == "safe"


def test_kun_det_nye_taeller(som, billede):  # noqa: F811
    """Stod de samme ord i den tekst, hun svarede »fri« ud fra, er der taget stilling. Et nyt ord er nyt."""
    def saet(tekst):
        with SessionLocal() as db:
            p = db.get(Product, EAN)
            p.ingredients_text, p.ingredients_hash = tekst, m.ingredients_hash(tekst)
            db.commit()
        assert som["mor"].post(f"/api/products/{EAN}/confirm", json={"verdicts": {"maelkeprotein": "free", "aeg": "free"}, "ingredients_text": tekst}).status_code == 200
    saet("Majs, sødmælk")
    ret = billede("Majs, sødmælk, salt")
    assert _overalt(som["mor"])[0] == "safe"
    ret("Majs, sødmælk, valle")
    assert _overalt(som["mor"])[0] == "caution", "gul og ikke rød: listen har hun svaret på"
    saet("Majs. Kan indeholde spor af mælk")
    ret("Majs. Kan indeholde spor af mælk")
    assert _overalt(som["mor"])[0] == "safe"
    ret("Majs, mælk")
    assert _overalt(som["mor"])[0] == "caution", "fra spor til indhold er nyt"


def test_spor_paa_billedet_foelger_valget_om_spor(som, billede):  # noqa: F811
    billede("Majs. Kan indeholde spor af mælk")
    with SessionLocal() as db:
        p = db.get(Product, EAN)
        v = db.scalar(select(Verdict).join(Allergen, Allergen.id == Verdict.allergen_id).where(Verdict.product_ean == EAN, Allergen.slug == "maelkeprotein"))
        faa = lambda valg: m._nyt_paa_billedet(db, p, "maelkeprotein", v, {"maelkeprotein": valg})  # noqa: E731
        assert faa("spor_ok") is None
        assert faa("strict").state.value == faa("spor_nej").state.value == "trace_risk", "gul, også når spor er et nej"


def test_et_indeholder_og_det_listen_siger_staar_ved_magt(som, billede):  # noqa: F811
    assert som["mor"].post(f"/api/products/{EAN}/confirm", json={"verdicts": {"maelkeprotein": "contains", "aeg": "free"}}).status_code == 200
    billede("Majs, sødmælk")
    farve, basis, _ = _overalt(som["mor"])
    assert farve == "unsafe" and basis["maelkeprotein"] == "manual"


def test_et_nyt_fri_uden_forside_afvises_ogsaa_her(som, billede, monkeypatch):  # noqa: F811
    monkeypatch.setattr(m, "KRAEV_FORSIDE", True)
    billede("Majs, sødmælk")
    r = som["mor"].post(f"/api/products/{EAN}/confirm", json={"verdicts": {"maelkeprotein": "free", "aeg": "free"}})
    assert r.status_code == 409 and "forsiden" in r.json()["detail"]


def test_fjern_og_en_fjernet_vare(som, billede):  # noqa: F811
    """Fjernet fra listen, mens billedet ikke var læst: når det er læst og nævner noget, er det et nyt spørgsmål."""
    mor = som["mor"]
    ret = billede(None)
    with SessionLocal() as db:
        db.add(ReviewItem(household_id=default_household(db).id, product_ean=EAN, reason="nyt_foto", created_at=dt.datetime(2026, 1, 1)))
        db.commit()
    assert mor.post(f"/api/queue/{EAN}/fjern").status_code == 200
    assert all(v["ean"] != EAN for v in mor.get("/api/queue").json())
    ret("Majs, sødmælk")
    assert any(v["ean"] == EAN for v in mor.get("/api/queue").json())


def test_uden_login_taeller_en_gammel_stemme_ikke_som_fri(mange, billede):  # noqa: F811
    hus_, stem = mange
    stem("f", "f", "f")
    sti = f"/api/scan/{EAN}?allergens=aeg"
    assert hus_["anonym"].get(sti).json()["result"] == "safe"
    with SessionLocal() as db:
        db.execute(update(Verdict).where(Verdict.product_ean == EAN).values(decided_at=m.now().replace(tzinfo=None)))
        db.commit()
    billede("Hvedemel, æg")
    d = hus_["anonym"].get(sti).json()
    assert d["result"] != "safe"
    assert next(v["status"] for v in hus_["anonym"].get("/api/soeg?allergens=aeg&q=kiks").json()["varer"] if v["ean"] == EAN) == d["result"]
    # Og en anden families gamle »fri« foreslås ikke.
    a = hus_["mor"].get(sti).json()["allergens"][0]
    assert a["anden"] is None


def test_udklippet_laves_en_gang_pr_billede(monkeypatch, tmp_path):
    """6 ms for hvert allergen for hvert billede: med 150 genfotograferede varer tog »Find vare« over et kvart minut."""
    import json
    kald, foto = [], tmp_path / "a.jpg"
    monkeypatch.setattr(ocr_klient, "efterbehandl", lambda t, _: kald.append(t) or {"text": t, "raw": t})
    fil = ocr_klient.laest_fil(foto)
    fil.write_text(json.dumps({"laeser": ocr_klient.LAESER, "svar": {"text": "Majs, mælk", "confidence": 95}}))
    assert [ocr_klient.gemt_tekst(foto) for _ in range(9)] == ["Majs, mælk"] * 9 and len(kald) == 1
    fil.write_text(json.dumps({"laeser": ocr_klient.LAESER, "svar": {"text": "Majs", "confidence": 95}}))
    import os
    os.utime(fil, ns=(1, 1))
    assert ocr_klient.gemt_tekst(foto) == "Majs", "læst igen"


def test_en_ny_laeser_goer_ikke_en_gul_vare_groen_igen(monkeypatch, tmp_path):
    """Skifter læseren, skal hvert billede læses igen. Til da gælder den gamle læsning, og der er bestilt en ny."""
    import json
    bestilt, foto = [], tmp_path / "b.jpg"
    monkeypatch.setattr(ocr_klient, "forlaes", lambda f, prio=0: bestilt.append(f))
    ocr_klient.laest_fil(foto).write_text(json.dumps({"laeser": "en-gammel", "svar": {"text": "Ingredienser: majs, mælk", "confidence": 95}}))
    assert "mælk" in (ocr_klient.gemt_tekst(foto) or "") and bestilt == [foto]
