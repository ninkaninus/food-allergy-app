"""En linje på pakken, læseren så, men ikke kunne læse, må ikke bare blive væk (0.75.0)."""
import types
from pathlib import Path

import pytest

from app import main as m
from app import ocr_klient as k
from app.ocr import HUL

o = pytest.importorskip("ocr_service.main")

LINJER = ["Ingredienser: majs,", "vand, olie, sukker,", "salt, eddike.", "Opbevaring: Ved stuetemperatur."]


def _boks(nr, x=100, b=600, h=30):
    y = 1000 + 40 * nr
    return [(x, y), (x + b, y), (x + b, y + h), (x, y + h)]


class _Motor:
    """Spiller RapidOCR: `svar` er det, en linje bliver læst som, når den klippes smallere."""
    text_score = 0.5

    def __init__(self, svar):
        self.svar, self.kald = svar, []

    def recognize_txt(self, udsnit):
        self.kald.append([u.shape for u in udsnit])
        t = [self.svar] * len(udsnit)
        return types.SimpleNamespace(txts=[x[0] for x in t], scores=[x[1] for x in t])


def _rec(*par):
    return types.SimpleNamespace(txts=tuple(p[0] for p in par), scores=tuple(p[1] for p in par))


class _Udsnit:
    """Det af et numpy-billede, koden bruger. Testene kører uden numpy."""

    def __init__(self, h, b):
        self.shape = (h, b, 3)

    def __getitem__(self, raekker):
        return _Udsnit(len(range(self.shape[0])[raekker]), self.shape[1])


U = [_Udsnit(30, 600)] * 3


def test_en_usikker_linje_laeses_igen_smallere():
    rec, e = _rec(("majs", .97), ("2se e trtret", .41), ("salt", .96)), _Motor(("sukker, mælk", .98))
    o._laes_igen(e, U, rec)
    assert rec.txts == ("majs", "sukker, mælk", "salt")
    assert len(e.kald) == 1 and all(h < 30 and b == 600 for h, b, _ in e.kald[0]), "kun den usikre, og kun smallere"


def test_en_daarlig_laesning_afloeses():
    rec = _rec(("orronsaft geri", .74), ("vand", .97), ("salt", .96))
    o._laes_igen(_Motor(("citronsaft, geleringsmiddel", .99)), U, rec)
    assert rec.txts[0].startswith("citronsaft")


def test_et_meget_daarligt_billede_tager_ikke_al_tiden():
    """Resten læses ikke igen, men de er stadig huller."""
    rec, e = _rec(*[("..", .2)] * 100), _Motor(("x", .1))
    o._laes_igen(e, [_Udsnit(30, 600)] * 100, rec)
    assert sum(map(len, e.kald)) == o.IGEN_HOEJST * len(o.TAG_AF) and set(rec.txts) == {o.HUL}


@pytest.mark.parametrize("foer, efter", [((".. a", .3), o.HUL), (("", 0.0), o.HUL), (("sodmaelk", .7), "sodmaelk")])
def test_kan_den_stadig_ikke_laeses_er_der_et_hul(foer, efter):
    rec = _rec(("majs", .97), foer, ("salt", .96))
    o._laes_igen(_Motor(("volapyk", .6)), U, rec)
    assert rec.txts == ("majs", efter, "salt"), "en usikker gætning afløser intet"


def test_linjer_der_ikke_skulle_laeses_er_ikke_huller():
    """På et drejet billede læses kun de linjer, den oprejste mangler. Resten er tomme med vilje."""
    rec = _rec(("", 0.0), ("", 0.0), ("salt", .96))
    e = _Motor(("x", .9))
    o._laes_igen(e, U, rec, {2})
    assert rec.txts == ("", "", "salt") and not e.kald


def _res(huller=(), linjer=LINJER, spring=1):
    nr = [i if i < spring else i + 1 for i in range(len(linjer))]
    return types.SimpleNamespace(boxes=[_boks(i) for i in nr], txts=linjer, scores=[.97] * len(linjer), huller=list(huller))


def test_hullet_staar_hvor_linjen_mangler():
    assert o.huller(_res([_boks(1)]), None, 0) == [1]
    assert o.huller(_res([_boks(1), _boks(5)]), None, 0) == [1, 4], "også den sidste linje"
    assert o.huller(_res(), None, 0) == []


@pytest.mark.parametrize("boks", [
    _boks(1, x=2000), _boks(30), _boks(1, b=90), _boks(1, h=90),     # en anden spalte, langt væk, et stykke af et ord, et billede
    _boks(2),                                                         # der er læst en linje netop dér
])
def test_streger_og_moenster_er_ikke_huller(boks):
    assert o.huller(_res([boks]), None, 0) == []


def test_hullet_flytter_ikke_teksten():
    r = _res([_boks(1)])
    assert o.laeseorden(r.boxes, r.txts) == LINJER


def _svar(**mere):
    return {"text": "\n".join(LINJER), "confidence": 95.0, **mere}


def test_maerket_staar_i_teksten():
    u = k._med_mere(_svar(huller=[1]))
    assert u["text"] == f"majs, {HUL} vand, olie, sukker, salt, eddike." and u["huller"] == 1 and HUL in u["raw"]


def test_et_hul_i_opbevaringen_siges_ikke():
    u = k._med_mere(_svar(huller=[4]))
    assert HUL not in u["text"] and u["huller"] == 0


@pytest.mark.parametrize("huller", [None, [], [99], [-1], ["1"], "1", {"a": 1}, [True]])
def test_et_maerkeligt_svar_koster_ikke_teksten(huller):
    u = k._med_mere(_svar(huller=huller))
    assert u["text"] == k._med_mere(_svar())["text"] and u["huller"] == 0


def test_et_ord_delt_over_hullet_doemmes_stadig():
    """Mærket må ikke skjule et allergen, der fandtes uden det."""
    u = k._med_mere({"text": "Ingredienser: majs, skummet-\nmælkspulver, salt.", "confidence": 95.0, "huller": [1]})
    assert u["huller"] == 1, "det siges, også når det ikke kan placeres"
    assert next(a for a in m._tjek_tekst(u["text"], u["raw"], {}, u.get("mere", "")) if a["slug"] == "maelkeprotein")["state"] == "contains"


def test_maerket_ligner_intet_allergen():
    for a in m._tjek_tekst(f"majs, {HUL} vand, salt", "", {}):
        assert a["state"] == "unknown" and not a["evidence"] and not a["uden_for"], a["slug"]


def test_begge_sider_bruger_samme_maerke():
    side = Path(m.__file__).parent / "static" / "index.html"
    assert f"const HUL = '{HUL}';" in side.read_text(encoding="utf-8")


def test_der_laeses_kun_igen_saa_laenge_der_er_tid(monkeypatch):
    """Et stort, stribet billede tog 43 sekunder i stedet for 10, og appen venter højst 30."""
    ur = [100.0]
    monkeypatch.setattr(o.time, "monotonic", lambda: ur[0])

    class Langsom(_Motor):
        def recognize_txt(self, udsnit):
            ur[0] += 1.5
            return super().recognize_txt(udsnit)
    rec, e = _rec(*[("..", .2)] * 24), Langsom(("x", .1))
    o._laes_igen(e, [_Udsnit(30, 600)] * 24, rec)
    assert len(e.kald) == 3 and set(rec.txts) == {o.HUL}, "resten siges stadig at mangle"
    monkeypatch.setattr(o, "_kom", ur[0] - o.IGEN_SENEST - 1)
    rec, e = _rec(("..", .2)), Langsom(("sukker", .99))
    o._laes_igen(e, U[:1], rec)
    assert not e.kald and rec.txts == (o.HUL,), "og slet ikke, når det allerede er sent"


def test_maerket_er_ikke_en_ingrediens_i_soegningen():
    from app import ingredients as ix
    from app.db import SessionLocal, init_db
    from app.models import Ingredient, Product
    from sqlalchemy import select
    init_db()
    with SessionLocal() as db:
        db.add(Product(ean="5700000075001", ingredients_text=f"Majs, {HUL} salt"))
        db.flush()
        ix.index_product(db, "5700000075001", None, [], f"Majs, {HUL} salt")
        db.flush()
        navne = [str(v) for i in db.scalars(select(Ingredient)) for v in vars(i).values()]
        assert not any("???" in n for n in navne)
        db.rollback()
