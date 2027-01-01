"""Billeder, ingen har spurgt til, læses i baggrunden, når der er ro (0.78.0). Uden at nogen kommer til at vente."""
import json
import threading
import time

import pytest

from app import ocr_klient as k


def _foto(mappe, navn, laeser=None):
    f = mappe / navn
    f.write_bytes(navn.encode())
    if laeser:
        k.laest_fil(f).write_text(json.dumps({"laeser": laeser, "svar": {"ok": True, "text": "Majs", "confidence": 95}}))
    return f


@pytest.fixture
def i_ro(monkeypatch):
    """Løkken uden pauser. Den stoppes ved at give den en tom liste."""
    monkeypatch.setattr(k, "RO_PAUSE", .01)
    monkeypatch.setattr(k, "RO_RUNDE", .01)
    monkeypatch.setattr(k, "_nede_til", 0.0)
    k._proevet.clear()
    k._i_ro.clear()
    liste = []
    yield liste, lambda: k.start_i_ro(lambda: list(liste))
    liste.clear()
    time.sleep(.05)
    k._koe.join()


def _vent(betingelse):
    for _ in range(300):
        if betingelse():
            return True
        time.sleep(.01)
    return False


def test_kun_dem_der_ikke_er_laest_af_den_nye_laeser(tmp_path, monkeypatch, i_ro):
    liste, start = i_ro
    laest = []
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: laest.append(data.decode()) or {"ok": True, "text": "REMA 1000", "confidence": 95})
    liste += [_foto(tmp_path, "ny.jpg"), _foto(tmp_path, "laest.jpg", k.LAESER), _foto(tmp_path, "gammel.jpg", "en-gammel"), tmp_path / "slettet.jpg"]
    start()
    assert _vent(lambda: len(laest) == 2)
    time.sleep(.1)
    assert laest == ["ny.jpg", "gammel.jpg"], "de nyeste først, og hvert kun én gang"
    assert "REMA" in k.raa_tekst(tmp_path / "ny.jpg")


def test_den_venter_mens_nogen_venter(tmp_path, monkeypatch, i_ro):
    liste, start = i_ro
    laest = []
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: laest.append(data) or {"ok": True, "text": "x", "confidence": 95})
    monkeypatch.setattr(k, "_spoerger", 1)
    liste.append(_foto(tmp_path, "a.jpg"))
    start()
    time.sleep(.15)
    assert not laest and not k._i_koe
    monkeypatch.setattr(k, "_spoerger", 0)
    assert _vent(lambda: laest)


def test_det_gaar_ikke_i_ring_naar_laeseren_er_nede(tmp_path, monkeypatch, i_ro):
    liste, start = i_ro
    forsoeg = []
    monkeypatch.setattr(k, "_fra_tjeneste", lambda data: forsoeg.append(data))      # None: den svarede ikke
    liste.append(_foto(tmp_path, "a.jpg"))
    start()
    assert _vent(lambda: forsoeg)
    time.sleep(.2)
    assert len(forsoeg) == 1, "prøves igen om nogle timer"


def test_et_billede_der_vaelter_laeseren_goer_det_ikke_i_hver_runde(tmp_path, monkeypatch, i_ro):
    liste, start = i_ro
    forsoeg = []
    monkeypatch.setattr(k, "NEDE_I", .01)

    def post(*_, **__):
        forsoeg.append(1)
        raise k.httpx.ReadTimeout("x")
    monkeypatch.setattr(k.httpx, "post", post)
    liste.append(_foto(tmp_path, "a.jpg"))
    start()
    assert _vent(lambda: forsoeg)
    time.sleep(.3)
    assert len(forsoeg) == 1, "det prøves igen om nogle timer"


def test_et_nyt_billede_gaar_foran(tmp_path, monkeypatch):
    raekke, slip = [], threading.Event()
    monkeypatch.setattr(k, "_svar", lambda foto: (slip.wait(5), raekke.append(foto.name)))
    for navn, prio in (("igang", 2), ("gammel", 2), ("forside", 1), ("deklaration", 0)):
        k.forlaes(tmp_path / navn, prio)
        time.sleep(.05)
    slip.set()
    k._koe.join()
    assert raekke == ["igang", "deklaration", "forside", "gammel"]
