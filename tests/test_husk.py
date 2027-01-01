"""Motoren husker sine svar (0.46.0). Den må aldrig huske et forkert."""
import random

import pytest

from app.db import RULES
from app.matcher import _edit_distance, _fuzzy_spans, fold

TEKSTER = ["Hvedemel, vand, smør, salt", "Majs. Kan indeholde spor af mælk og nødder", "SKUMMETM/ELKSPULVER, sukkcr, aeggepulver", "Vand", "", None,
           "Sojalecitin, vallepulver, farvestof E120", "hvldcmel, srnør, jordbaer, hasselnodder"]
TAGS = [(None, None), (["en:milk"], []), ([], ["en:milk", "en:eggs"]), (["en:nuts"], ["en:soybeans"])]


def _alt(v):
    return v.allergen_slug, v.state, v.basis, [(h.pattern, h.start, h.end, h.excerpt) for h in v.hits]


def test_det_huskede_er_det_samme_som_at_regne_forfra():
    for _ in range(2):
        for t in TEKSTER:
            for a, s in TAGS:
                for slug in RULES.allergens:
                    for ocr, gaet, spor in ((False, True, True), (True, True, True), (True, False, True), (False, True, False), (True, True, False)):
                        assert _alt(RULES.evaluate(slug, t, a, s, ocr=ocr, gaet=gaet, spor=spor)) == _alt(
                            RULES._evaluate(slug, t, tuple(a or ()), tuple(s or ()), ocr, gaet, spor))


def test_en_der_retter_i_svaret_retter_ikke_i_det_huskede():
    """_doem() gør et spor til »indeholder« for den, der har valgt det. Det må ikke smitte."""
    foer = _alt(RULES.evaluate("maelkeprotein", TEKSTER[1]))
    v = RULES.evaluate("maelkeprotein", TEKSTER[1])
    v.state, v.hits[0].start = "contains", None
    v.hits.clear()
    assert _alt(RULES.evaluate("maelkeprotein", TEKSTER[1])) == foer


def test_valget_om_spor_er_en_del_af_det_huskede():
    med, uden = (RULES.evaluate("maelkeprotein", TEKSTER[1], spor=s).state.value for s in (True, False))
    assert (med, uden) == ("trace_risk", "unknown")


def test_genvejen_i_gaettet_springer_aldrig_et_traef_over():
    """Den gamle vej prøvede hvert ord. Samme svar, også med bogstaver byttet, tabt og lagt til."""
    def alle(text, patterns):
        ud = []
        for raw in patterns:
            pat = fold(raw.lower())
            if len(pat) < 5 or " " in raw:
                continue
            graense = 1 if len(pat) < 9 else 2
            for ord_ in fold(text).split():
                trin = max(1, len(pat) // 3)
                kand = [ord_] + ([ord_[i:i + len(pat)] for i in range(0, len(ord_) - len(pat) + 1, trin)] if len(ord_) > len(pat) else [])
                if any(_edit_distance(k, pat, graense) <= graense for k in kand):
                    ud.append(raw)
                    break
        return ud

    r = random.Random(46)
    for _ in range(1500):
        moenstre = r.sample([p for a in RULES.allergens.values() for p in a["gaet"]], 4)
        ord_ = []
        for p in moenstre:
            b = list(fold(p.lower()).replace(" ", ""))
            for _ in range(r.randint(0, 3)):
                i = r.randrange(len(b) or 1)
                r.choice([lambda: b.__setitem__(i, r.choice("aeiou1l")) if b else None, lambda: b.pop(i) if b else None, lambda: b.insert(i, r.choice("rnst"))])()
            ord_.append(r.choice(["", "for", "rn"]) + "".join(b) + r.choice(["", "pulver", "en"]))
        tekst = " ".join(o for o in ord_ if o)
        assert [h[0] for h in _fuzzy_spans(tekst, moenstre)] == alle(tekst, moenstre), tekst


@pytest.mark.parametrize("slug,navn", [("banan", "Babybanan"), ("banan", "Mango"), ("tomat", "Snacktomater"), ("banan", None)])
def test_ligner_husker_ogsaa_det_rigtige(slug, navn):
    if slug in RULES.allergens:
        assert RULES.ligner(slug, navn) == RULES._ligner(slug, navn) == RULES.ligner(slug, navn)
