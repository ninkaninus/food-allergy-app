"""En lille etiket på et glas læses en gang til, tættere på, og navnet hentes fra den (0.56.0)."""
import types

import pytest

from app import main as m
from app import navneforslag as n
from app import ocr_klient as k

o = pytest.importorskip("ocr_service.main")
from PIL import Image  # noqa: E402


def _linje(x, y, b=600, h=30):
    return [(x, y), (x + b, y), (x + b, y + h), (x, y + h)]


ETIKET = [_linje(900, 1000 + 40 * i) for i in range(6)]


def test_etiketten_er_uden_datoen_paa_laaget():
    v, t, h, b = o.etiketten([*ETIKET, _linje(2500, 50, 200)], (3200, 2400))
    assert 800 < v <= 900 and 900 < t <= 1000 and 1500 <= h < 1600 and 1230 <= b < 1300


def test_intet_at_klippe():
    assert o.etiketten(ETIKET[:2], (3200, 2400)) is None
    assert o.etiketten([_linje(10, 40 * i, 1500) for i in range(30)], (1560, 1250)) is None, "den fylder allerede det hele"


def _res(tekster, sikker):
    return types.SimpleNamespace(boxes=ETIKET[:len(tekster)], txts=tekster, scores=[sikker] * len(tekster))


@pytest.mark.parametrize("sikker, brugt, igen", [(.85, 1, True), (.95, 1, False), (.85, 12, False)])
def test_kun_en_daarlig_laesning_og_kun_naar_der_er_tid(monkeypatch, sikker, brugt, igen):
    kald = []
    monkeypatch.setattr(o, "laes_opret", lambda img: kald.append(img.size) or (_res(["x"] * 6, .93), None, 0))
    assert (o.naerlaes(Image.new("RGB", (3200, 2400)), _res(["y"] * 6, sikker), 0, brugt) is not None) is igen
    assert len(kald) == igen and all(1500 < w <= 2400 for w, _ in kald)


def test_fejler_den_gaelder_den_foerste(monkeypatch):
    def bang(img):
        raise RuntimeError
    monkeypatch.setattr(o, "laes_opret", bang)
    assert o.naerlaes(Image.new("RGB", (3200, 2400)), _res(["y"] * 6, .8), 0, 1) is None


def _send(monkeypatch, foerste, anden):
    import io

    from starlette.datastructures import UploadFile
    svar = iter([(_res(*foerste), None, 0), (_res(*anden), None, 0)])
    monkeypatch.setattr(o, "laes_opret", lambda img: next(svar))
    monkeypatch.setattr(o, "laeseorden", lambda b, t, v, d: list(t))
    b = io.BytesIO()
    Image.new("RGB", (3200, 2400)).save(b, "JPEG")
    return o.ocr(UploadFile(io.BytesIO(b.getvalue())))


def test_begge_laesninger_foelger_med(monkeypatch):
    daarlig = (["volapyk", "sodmaelk", "tekst"], .8)
    d = _send(monkeypatch, daarlig, (["Ingredienser: majs", "vand", "salt"], .95))
    assert d["text"].startswith("Ingredienser: majs") and "sodmaelk" in d["mere"] and d["confidence"] == 95.0
    d = _send(monkeypatch, daarlig, (["Ingredienser: majs, vand", "salt"], .99))
    assert d["text"].startswith("Ingredienser") and d["confidence"] == 80.0, "færre linjer er ikke sikrere"
    d = _send(monkeypatch, daarlig, (["a"], .99))
    assert "sodmaelk" in d["text"] and d["mere"] == "a", "en kort stump afløser ikke det hele"


def test_et_fund_i_den_anden_laesning_kan_ikke_blive_fri():
    u = k._med_mere({"text": "Ingredienser: majs, vand, salt.", "confidence": 95.0, "mere": "Ingredienser: majs, sødmælk"})
    maelk = next(a for a in m._tjek_tekst(u["text"], u["raw"], {}) if a["slug"] == "maelkeprotein")
    assert "mælk" not in u["text"] and maelk["uden_for"], "det skal siges, og »Resten er fri« gælder det ikke"


@pytest.mark.parametrize("mere, slug", [
    ("Kan indeholde spor af jordnødder", "jordnoed"), ("Kan indeholde spor af mælk.", "maelkeprotein"), ("vand, skovbær", "jordbaer"),
    ("vand, skummetmaalkspulver", "maelkeprotein"), ("salt, sødmælk", "maelkeprotein"),
])
def test_spor_og_fejllaeste_ord_i_den_fravalgte_laesning_siges(mere, slug):
    """Udsnittet tager ikke en sporlinje med, der står for sig. Så stod advarslen kun i den
    første læsning og forsvandt, når den anden vandt (fundet i gennemgangen)."""
    u = k._med_mere({"text": "Ingredienser: majs, vand, salt.", "confidence": 95.0, "mere": mere})
    a = next(x for x in m._tjek_laesning({**u, "engine": "rapidocr"}, {})["allergens"] if x["slug"] == slug)
    assert a["state"] == "unknown" and a["uden_for"]
    assert slug in m._naevnt_i(u["text"], u["raw"], frozenset(), u["mere"] if "mere" in u else mere), "også som ældre billede"


def test_den_fravalgte_laesning_goer_intet_roedt_til_mindre(monkeypatch):
    u = k._med_mere({"text": "Ingredienser: majs, mælk", "confidence": 95.0, "mere": "Kan indeholde spor af mælk"})
    a = next(x for x in m._tjek_laesning({**u, "engine": "rapidocr"}, {})["allergens"] if x["slug"] == "maelkeprotein")
    assert a["state"] == "contains"


def er_mad(o_):
    return m.gruppe(o_, m._soegenoegle) != m.ANDET


@pytest.mark.parametrize("tekst, navn", [
    ("DK Laktosefri nodde-og\nkakaocreme. Ingredienser:\nSukker", "Laktosefri nødde- og kakaocreme"),
    ("Finvalsede havregryn.\nNettovægt: 500 g\nINGREDIENSER: havre", "Finvalsede havregryn"),
    ("HVEDEKIKS\nIngredienser: hvedemel", "Hvedekiks"),
    ("Læs mere på ra.org\nRainforest Alliance kakao\nIngredienser: sukker", None),
    ("Opbevares køligt\nIngredienser: majs", None), ("majs, vand", None), ("", None), (None, None),
    ("Kan indeholde spor af mælk\nIngredienser: majs", None),
])
def test_navnet_staar_lige_foer_listen(tekst, navn):
    assert n.fra_etiket(tekst, er_mad) == navn


def test_vaegt_og_andel_er_ikke_et_navn():
    ordene = n.forslag("REMA1000\nABRIKOS\nSTIKKELSBAER\nMARMELADE\n400g|50% FRUGT")
    assert ordene == ["REMA 1000", "abrikos", "stikkelsbær", "marmelade"]
    assert n.samlet(ordene, er_mad, ["REMA 1000"]) == "Abrikos stikkelsbær marmelade, REMA 1000"
