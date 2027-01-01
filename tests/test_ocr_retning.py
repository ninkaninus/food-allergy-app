"""
En pakke fotograferet på siden eller på hovedet skal læses som en, der holdes
opret.

PP-OCR læser godt nok linjer på tværs, men dårligere, og linjerne kom i
billedets rækkefølge, ikke i tekstens: lå pakken på siden, stod
ingredienslisten FØR »Ingredienser:«, og appen klippede den væk. Sådan blev et
jordbær overset. Nu ses retningen på boksene og linjeklassifikatorens svar,
billedet drejes opret, og først dér læses tegnene.

Testene her kører uden OCR-modeller. Boksene er tegnet i hånden, som detektoren
ville have givet dem, motoren er en attrap, og varen er opdigtet.
"""
import math
import pathlib
import sys

import pytest
from PIL import Image

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.ocr import extract_section
from ocr_service import main as tj


def _linje(x, y, bredde, hoejde=40):
    return [(x, y), (x + bredde, y), (x + bredde, y + hoejde), (x, y + hoejde)]


# I den rækkefølge, et menneske læser den.
ETIKET = [
    (_linje(100, 100, 420), "Havrekiks"),
    (_linje(100, 150, 900), "Ingredienser: havremel, sukker,"),
    (_linje(100, 200, 880), "palmefedt, tørrede jordbær (2 %),"),
    (_linje(100, 250, 500), "salt, hævemiddel."),
    (_linje(100, 300, 820), "Opbevares tørt og ikke for varmt."),
    (_linje(100, 350, 640), "Nettovægt: 200 g"),
]
TEKST = [t for _, t in ETIKET]


def _fotograferet(etiket, grader, sikker=0.99):
    """
    Etiketten, som læseren ser den, når pakken ligger drejet `grader` med uret:
    bokse med hjørnerne i detektorens orden, klassifikatorens svar pr. linje,
    og linjerne i detektorens rækkefølge (oppefra, så fra venstre).
    """
    v = math.radians(grader)
    cos, sin = math.cos(v), math.sin(v)
    ud = []
    for boks, tekst in etiket:
        p = sorted((x * cos - y * sin, x * sin + y * cos) for x, y in boks)
        (ov, nv), (oh, nh) = sorted(p[:2], key=lambda q: q[1]), sorted(p[2:], key=lambda q: q[1])
        p = [ov, oh, nh, nv]
        # RapidOCR lægger et højt udsnit ned (en kvart omgang mod uret), og så
        # læses det fra boksens top mod dens bund. Står teksten den anden vej,
        # er udsnittet på hovedet, og det er dét, klassifikatoren svarer på.
        staaende = math.dist(p[0], p[3]) >= 1.5 * math.dist(p[0], p[1])
        til = p[3] if staaende else p[1]
        med = (til[0] - p[0][0]) * cos + (til[1] - p[0][1]) * sin > 0
        ud.append((p, ("0" if med else "180", sikker), tekst))
    ud.sort(key=lambda l: (round(l[0][0][1] / 10), l[0][0][0]))
    return [l[0] for l in ud], [l[1] for l in ud], [l[2] for l in ud]


def _drejet(etiket, grader, **kw):
    bokse, vendt, _ = _fotograferet(etiket, grader, **kw)
    return tj.drejning(tj.retning(bokse, vendt))


# --- retningen ---------------------------------------------------------------

@pytest.mark.parametrize("kvart", [0, 90, 180, 270])
@pytest.mark.parametrize("skaev", [-12, 0, 12])
def test_retningen_findes_ogsaa_naar_pakken_holdes_skaevt(kvart, skaev):
    assert _drejet(ETIKET, kvart + skaev) == kvart


def test_retningen_er_tekstens_egen_vinkel():
    """Ikke kun kvarte omgange: hældningen skal kunne rettes bagefter."""
    bokse, vendt, _ = _fotograferet(ETIKET, 98)
    dx, dy = tj.retning(bokse, vendt)
    assert math.degrees(math.atan2(dy, dx)) == pytest.approx(98, abs=0.5)


def test_faa_linjer_afgoer_ingenting():
    assert _drejet(ETIKET[:3], 90) == 0
    assert _drejet(ETIKET[:3], 180) == 0


def test_peger_teksten_to_veje_er_der_ingen_retning():
    """Halvdelen vandret, halvdelen lodret: intet gæt."""
    a = _fotograferet(ETIKET, 0)
    b = _fotograferet([([(x + 2000, y) for x, y in boks], t) for boks, t in ETIKET], 90)
    assert tj.retning(a[0] + b[0], a[1] + b[1]) is None


def test_en_sideflap_paa_tvaers_vender_ikke_en_opret_pakke():
    a = _fotograferet(ETIKET, 0)
    flap = _fotograferet([(_linje(3000, 0, 700), "Bedst før: se låget"),
                          (_linje(3000, 50, 500), "Batch 12")], 90)
    assert tj.drejning(tj.retning(a[0] + flap[0], a[1] + flap[1])) == 0


def test_et_datostempel_paa_tvaers_retter_ikke_en_drejet_pakke_op():
    a = _fotograferet(ETIKET, 270)
    stempel = _fotograferet([(_linje(0, 2000, 300), "12.03.27")], 0)
    assert tj.drejning(tj.retning(a[0] + stempel[0], a[1] + stempel[1])) == 270


def test_en_enkelt_vendt_linje_vender_ikke_en_opret_pakke():
    """Klassifikatoren tager fejl af hver halvfjerdsindstyvende oprette linje."""
    bokse, vendt, _ = _fotograferet(ETIKET, 0)
    vendt[3] = ("180", 0.97)            # den korteste lange linje: 500 af 4260
    assert tj.drejning(tj.retning(bokse, vendt)) == 0


def test_paa_hovedet_kraever_ikke_et_flertal():
    """
    På en linje på hovedet siger klassifikatoren langtfra altid »180« med
    sikkerhed, men på en opret linje gør den det næsten aldrig. Tre af ti er
    derfor nok.
    """
    bokse, vendt, _ = _fotograferet(ETIKET, 180)
    usikre = [("180", 0.6) if t in (TEKST[1], TEKST[2]) else v
              for v, t in zip(vendt, _fotograferet(ETIKET, 180)[2])]
    assert tj.drejning(tj.retning(bokse, usikre)) == 180
    assert tj.drejning(tj.retning(bokse, [("180", 0.6)] * len(bokse))) == 0


def test_naesten_kvadratiske_bokse_stemmer_ikke():
    bokse = [[(x, 0), (x + 50, 0), (x + 50, 60), (x, 60)] for x in range(0, 600, 100)]
    assert tj.retning(bokse, [("180", 0.99)] * len(bokse)) is None


@pytest.mark.parametrize("vendt", [None, [], [("0", 1.0)]])
def test_uden_klassifikatorens_svar_er_der_ingen_retning(vendt):
    bokse, _, _ = _fotograferet(ETIKET, 90)
    assert tj.retning(bokse, vendt) is None
    assert tj.drejning(tj.retning(bokse, vendt)) == 0


def test_ingen_bokse_er_ingen_retning():
    assert tj.retning(None, None) is None
    assert tj.retning([], []) is None
    assert tj.laeseorden([], []) == []


# --- rækkefølgen ----------------------------------------------------------------

def test_et_opret_billede_laeses_praecis_som_foer():
    bokse, vendt, tekster = _fotograferet(ETIKET, 0)
    assert tj.opret(bokse, None) is bokse
    assert tj.laeseorden(bokse, tekster, vendt) == tj.i_spalter(bokse, tekster) == TEKST


def test_fejlen_listen_stod_foer_ordet_ingredienser():
    """Læst på tværs kom linjerne bagfra, og jordbærret blev klippet væk."""
    bokse, _, tekster = _fotograferet(ETIKET, 90)
    foer = tj.i_spalter(bokse, tekster)
    assert foer.index(TEKST[2]) < foer.index(TEKST[1])
    assert "jordbær" not in extract_section("\n".join(foer))


def test_haeldningen_rettes_naar_billedet_er_drejet_opret():
    """
    Efter en kvart omgang står en skævt holdt pakke stadig skævt, og så kommer
    den korte titel efter den lange linje under den.
    """
    bokse, vendt, tekster = _fotograferet(ETIKET, -10)
    assert tj.i_spalter(bokse, tekster, afsnit=True) != TEKST
    assert tj.laeseorden(bokse, tekster, vendt, drejet=90) == TEKST


def _taet_etiket():
    """
    To afsnit side om side, og en dato nedenunder midt imellem dem. Datoen
    fylder hullet mellem spalterne ud, så i_spalter() ikke finder det, og
    højre afsnit står en anelse lavere, så linjerne flettes.
    """
    venstre = [(_linje(100, 100 + 90 * i, b, 80), f"venstre {i}")
               for i, b in enumerate([600, 580, 560, 400, 300])]
    hoejre = [(_linje(760, 110 + 90 * i, b, 80), f"højre {i}")
              for i, b in enumerate([640, 600, 500, 620, 300])]
    bund = [(_linje(460, 700, 200, 80), "Bedst før:"), (_linje(560, 800, 280, 80), "12.03.27"),
            (_linje(700, 900, 280, 80), "L 4471")]
    return venstre + hoejre + bund


def test_afsnit_flettes_ikke_naar_billedet_er_drejet_opret():
    etiket = _taet_etiket()
    for skaev in (0, 8, -8):
        bokse, vendt, tekster = _fotograferet(etiket, skaev)
        assert tj.laeseorden(bokse, tekster, vendt, drejet=90) == [t for _, t in etiket], skaev


def test_oprette_fotos_laeses_stadig_praecis_som_foer():
    """
    Afsnitslæsningen er kun slået til for pakker, der lå drejet, hvor
    rækkefølgen i forvejen var tilfældig. På oprette fotos ville den flytte
    linjer i hvert fjerde udklip, og dem har ingen set efter endnu.
    """
    etiket = _taet_etiket()
    bokse, vendt, tekster = _fotograferet(etiket, 0)
    flettet = tj.i_spalter(bokse, tekster)
    assert flettet[:4] == ["venstre 0", "højre 0", "venstre 1", "højre 1"]
    assert tj.laeseorden(bokse, tekster, vendt) == flettet
    assert tj.i_spalter(bokse, tekster, afsnit=True) == [t for _, t in etiket]


def test_en_linje_i_hele_bredden_deler_ikke_afsnittet():
    """
    Ingredienslisten går tværs over etiketten, og under den står to spalter.
    Spaltelæsningen alene lægger de brede linjer i højre spalte og listens
    korte sidste linje i venstre, så listen mister sin hale.
    """
    liste = [(_linje(100, 100, 1400), "Ingredienser: havremel, sukker, palmefedt,"),
             (_linje(100, 150, 1400), "tørrede jordbær (2 %), salt, hævemiddel,"),
             (_linje(100, 200, 600), "naturlig aroma.")]
    venstre = [(_linje(100, 250 + 50 * i, 600), f"Opbevaring {i}") for i in range(4)]
    hoejre = [(_linje(900, 250 + 50 * i, 600), f"Næringsindhold {i}") for i in range(4)]
    bokse, vendt, tekster = _fotograferet(liste + venstre + hoejre, 0)

    uden = tj.i_spalter(bokse, tekster)
    assert uden.index("naturlig aroma.") < uden.index(liste[0][1])

    med = tj.laeseorden(bokse, tekster, vendt, drejet=90)
    assert med == [t for _, t in liste + venstre + hoejre]
    assert extract_section("\n".join(med)).endswith("naturlig aroma.")


def test_en_linje_to_linjer_nede_er_ikke_samme_afsnit():
    """Kun den NÆSTE linje følger med; et hul på en hel linje er et nyt afsnit."""
    a = [(_linje(100, 100, 600, 80), "a1"), (_linje(100, 190, 600, 80), "a2")]
    ved_siden_af = [(_linje(720, 200, 300, 80), "ved siden af")]
    b = [(_linje(100, 370, 600, 80), "b1"), (_linje(100, 460, 600, 80), "b2")]
    bokse, _, tekster = _fotograferet(a + ved_siden_af + b, 0)
    assert tj.i_spalter(bokse, tekster, afsnit=True) == ["a1", "a2", "ved siden af", "b1", "b2"]


# --- hele vejen, med en attrap af RapidOCR ----------------------------------

class _Trin:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _Foto:
    """Et billede, hvor pakken ligger drejet `grader` med uret."""

    # Attrappen drejer boksene om nulpunktet, ikke om et billedes hjørne. Med
    # et billede uden udstrækning passer det med tjenestens omregning.
    size = (0, 0)

    def __init__(self, grader, etiket=ETIKET):
        self.grader, self.etiket = grader % 360, etiket

    def transpose(self, metode):
        mod_uret = {Image.Transpose.ROTATE_90: 90, Image.Transpose.ROTATE_180: 180,
                    Image.Transpose.ROTATE_270: 270}[metode]
        return _Foto(self.grader - mod_uret, self.etiket)


class _Udsnit:
    """En linje klippet ud af billedet. Så bred som sin tekst, for motoren ordner dem efter bredde."""

    def __init__(self, grader, tekst, score):
        self.grader, self.tekst, self.score = grader, tekst, score
        self.shape = (10, 10 * len(tekst), 3)


class _Motor:
    """
    RapidOCR, som laes_opret() kalder den. I et billede, der ikke står opret,
    læses linjerne bagfra, så testene kan se, HVILKET billede tegnene kom fra.
    """
    text_score = 0.5
    use_rec = True
    text_rec = _Trin(rec_batch_num=2)

    def __init__(self, klassifikator=None, stoej=(), overset=()):
        self.klassifikator = klassifikator      # (foto, vendt) -> vendt: en, der tager fejl
        self.stoej = list(stoej)                # ekstra (boks, tekst, score, svar)
        self.overset = set(overset)             # linjer, detektoren ikke finder i et opret billede
        self.set = []                           # hvad der blev fundet og genkendt
        self.laest = []                         # linjerne i hvert kald af genkendelsen

    def load_img(self, billede):
        return billede

    def preprocess_img(self, billede):
        return billede, {}

    def run_ocr_steps(self, foto, op):
        assert not self.use_rec, "retningen skal kendes, før tegnene læses"
        bokse, vendt, tekster = _fotograferet(foto.etiket, foto.grader)
        if self.klassifikator:
            vendt = self.klassifikator(foto, vendt)
        linjer = [(b, t if foto.grader == 0 else t[::-1], 0.95, v)
                  for b, t, v in zip(bokse, tekster, vendt)
                  if foto.grader or t not in self.overset] + self.stoej
        self.set.append(("fundet", foto.grader))
        if not linjer:                          # som RapidOCR, når detektoren intet finder
            return (_Trin(boxes=None), _Trin(cls_res=None, img_list=None),
                    _Trin(txts=None, scores=None), [])
        return (_Trin(boxes=[l[0] for l in linjer]),
                _Trin(cls_res=[l[3] for l in linjer], img_list=[_Udsnit(foto.grader, l[1], l[2]) for l in linjer]),
                _Trin(txts=None, scores=None), [])

    def recognize_txt(self, udsnit):
        self.set.append(("genkendt", udsnit[0].grader))
        self.laest.append([u.tekst for u in udsnit])
        return _Trin(txts=[u.tekst for u in udsnit], scores=[u.score for u in udsnit])

    def build_final_output(self, ori, det, cls, rec, udsnit, op):
        # Som RapidOCR: tomme linjer og linjer under text_score smides væk.
        if det.boxes is None:
            return _Trin(boxes=None, txts=None, scores=None)
        # Den regner i de bokse, den får, så de kan ikke bruges igen.
        bokse, det.boxes[:] = list(det.boxes), [None] * len(det.boxes)
        if rec.txts is None:
            return _Trin(boxes=bokse, txts=None, scores=None)
        b = [(x, t, s) for x, t, s in zip(bokse, rec.txts, rec.scores)
             if t.strip() and s >= self.text_score]
        return _Trin(boxes=[x[0] for x in b], txts=tuple(x[1] for x in b),
                     scores=tuple(x[2] for x in b))


@pytest.fixture
def motor(monkeypatch):
    def saet(**kw):
        m = _Motor(**kw)
        monkeypatch.setattr(tj, "_engine", m)
        monkeypatch.setattr(tj, "_pixels", lambda img: img)
        # numpy hører til i læserens container, ikke her.
        monkeypatch.setattr(tj, "_orden", lambda b: sorted(range(len(b)), key=b.__getitem__))
        return m
    return saet


def _laest(foto):
    res, vendt, drejet = tj.laes_opret(foto)
    return tj.laeseorden(res.boxes, res.txts, vendt, drejet), drejet


def test_et_opret_billede_laeses_een_gang(motor):
    m = motor()
    assert _laest(_Foto(0)) == (TEKST, 0)
    assert m.set == [("fundet", 0), ("genkendt", 0)]


@pytest.mark.parametrize("grader", [90, 180, 270])
def test_en_drejet_pakke_drejes_opret_og_laeses_igen(motor, grader):
    """Teksten kommer fra det oprejste billede, i tekstens rækkefølge."""
    m = motor()
    linjer, drejet = _laest(_Foto(grader))
    assert (linjer, drejet) == (TEKST, grader)
    assert m.set == [("fundet", grader), ("fundet", 0), ("genkendt", 0)], "og kun de oprejste tegn læses"
    assert "jordbær" in extract_section("\n".join(linjer))


@pytest.mark.parametrize("grader", [90, 180, 270])
def test_en_linje_kun_den_foerste_laesning_fandt_gaar_ikke_tabt(motor, grader):
    """
    Detektoren finder ikke altid de samme linjer i det oprejste billede. Den,
    der mangler, hentes fra læsningen på tværs (her kendes den på, at attrappen
    læser bagfra dér) og sættes ind, hvor den stod.
    """
    m = motor(overset=[TEKST[2]])
    linjer, drejet = _laest(_Foto(grader))
    assert drejet == grader
    assert linjer == TEKST[:2] + [TEKST[2][::-1]] + TEKST[3:]
    assert m.set == [("fundet", grader), ("fundet", 0), ("genkendt", 0), ("genkendt", grader)]


@pytest.mark.parametrize("nr", range(len(TEKST)))
def test_en_hentet_linje_laeses_i_samme_portion_som_foer(motor, nr):
    """
    RapidOCR fylder en linje op til den bredeste i sin portion. Læses den i en anden
    portion, kan den få andre tegn, end da alle linjerne blev læst.
    """
    m = motor(overset=[TEKST[nr]])
    _laest(_Foto(90))
    efter_bredde = [t[::-1] for t in sorted(_fotograferet(ETIKET, 90)[2], key=len)]
    portioner = [efter_bredde[i:i + 2] for i in range(0, len(TEKST), 2)]
    assert m.laest[1:] == [p for p in portioner if TEKST[nr][::-1] in p]


def test_alle_de_linjer_den_oprejste_mangler_hentes(motor):
    vaek = [TEKST[0], TEKST[2], TEKST[5]]
    motor(overset=vaek)
    linjer, drejet = _laest(_Foto(270))
    assert drejet == 270
    assert linjer == [t[::-1] if t in vaek else t for t in TEKST]


@pytest.mark.parametrize("fejl", [RuntimeError("onnx"), MemoryError(), AttributeError("y")])
@pytest.mark.parametrize("trin", ["_mangler", "_tegn"])
def test_kan_de_manglende_linjer_ikke_findes_laeses_alle(motor, monkeypatch, trin, fejl):
    """Så læses der to gange som før. Den oprejste læsning gælder, og ingen linje tabes."""
    motor(overset=[TEKST[2]])
    monkeypatch.setattr(tj, trin, lambda *a: (_ for _ in ()).throw(fejl))
    linjer, drejet = _laest(_Foto(90))
    assert drejet == 90
    assert linjer == TEKST[:2] + [TEKST[2][::-1]] + TEKST[3:]


def test_en_linje_begge_laesninger_fandt_staar_der_kun_een_gang(motor):
    motor()
    res, vendt, _ = tj.laes_opret(_Foto(90))
    assert sorted(res.txts) == sorted(TEKST)
    assert len(res.boxes) == len(res.scores) == len(vendt) == len(TEKST)


def test_tog_afstemningen_fejl_gaelder_billedet_som_det_kom(motor):
    """
    Klassifikatoren mener hårdnakket, at alt står på hovedet. Efter drejningen
    står teksten så stadig ikke opret, og det er tegnet på, at den første
    afstemning ikke var til at stole på.
    """
    m = motor(klassifikator=lambda foto, vendt: [("180", 0.99)] * len(vendt))
    linjer, drejet = _laest(_Foto(0))
    assert drejet == 0
    assert m.set == [("fundet", 0), ("fundet", 180), ("genkendt", 0)]
    assert linjer == TEKST, "læst i billedet, som det kom, og i rækkefølgen som før"


def test_klassifikatorens_svar_foelger_linjerne_naar_nogle_smides_vaek(motor):
    """En tom linje og en usikker: kom deres svar med, passede resten ikke til boksene."""
    stoej = _linje(0, 0, 900)
    motor(stoej=[(stoej, "   ", 0.99, ("180", 1.0)), (stoej, "x", 0.2, ("180", 1.0))])
    res, vendt, _ = tj.laes_opret(_Foto(0))
    assert list(res.txts) == _fotograferet(ETIKET, 0)[2]
    assert vendt == _fotograferet(ETIKET, 0)[1]


def test_et_billede_uden_tekst(motor):
    m = motor()
    res, vendt, drejet = tj.laes_opret(_Foto(0, etiket=[]))
    assert (res.txts, vendt, drejet) == (None, None, 0)
    assert m.set == [("fundet", 0)], "intet at genkende"


def test_motoren_staar_som_foer_efter_en_fejl(motor):
    """use_rec slås fra undervejs. Den skal slås til igen, også når noget går galt."""
    m = motor()
    m.preprocess_img = lambda billede: (billede, {})
    m.run_ocr_steps = lambda foto, op: (_ for _ in ()).throw(RuntimeError("onnx"))
    with pytest.raises(RuntimeError):
        tj.laes_opret(_Foto(0))
    assert m.use_rec is True


@pytest.mark.parametrize("trin, nr", [("run_ocr_steps", 2), ("recognize_txt", 1)])
@pytest.mark.parametrize("fejl", [RuntimeError("onnx"), MemoryError(), ValueError("x"), AttributeError("y")])
def test_fejler_den_oprejste_laesning_laeses_billedet_som_det_kom(motor, trin, nr, fejl):
    """Linjerne i det er fundet. En fejl i den oprejste må ikke koste hele læsningen."""
    m, kald = motor(), []
    aegte = getattr(m, trin)

    def fejler_en_gang(*a, **kw):
        kald.append(1)
        if len(kald) == nr:
            raise fejl
        return aegte(*a, **kw)

    setattr(m, trin, fejler_en_gang)
    res, _, drejet = tj.laes_opret(_Foto(90))
    assert drejet == 0 and len(res.txts) == len(TEKST) and len(kald) == 2
    assert m.use_rec is True


def test_er_serveren_optaget_findes_linjerne_ikke_to_gange(motor, monkeypatch):
    """Appen går til reservelæseren efter 30 s. Så hellere en læsning på tværs end ingen."""
    m = motor()
    ur = iter([0.0, tj.SENEST / 2 + 1])
    monkeypatch.setattr(tj.time, "monotonic", lambda: next(ur))
    res, _, drejet = tj.laes_opret(_Foto(90))
    assert drejet == 0 and len(res.txts) == len(TEKST)
    assert m.set == [("fundet", 90), ("genkendt", 90)]


def test_en_langsom_server_drejer_stadig_en_etiket_med_faa_linjer(motor, monkeypatch):
    """Ni sekunder for at finde linjerne er langsomt, men få linjer er hurtigt læst."""
    motor()
    ur = iter([0.0, 9.0])
    monkeypatch.setattr(tj.time, "monotonic", lambda: next(ur))
    assert _laest(_Foto(90)) == (TEKST, 90)


def _linjer(antal, forhold=15):
    return [_Udsnit(0, "x" * forhold, 1.0) for _ in range(antal)]


# Læsetid i forhold til findetid, for hver linjebredde: det mindste og største, der er målt.
@pytest.mark.parametrize("maalt", [0.0015, 0.0034])
@pytest.mark.parametrize("antal", [4, 12, 30, 60, 120])
def test_der_drejes_altid_hvor_der_blev_drejet_foer(antal, maalt):
    """
    Før blev der drejet, når det tog højst ti sekunder at finde OG læse linjerne. Ingen
    af de pakker må nu blive læst på tværs, og heller ikke på en langsom server.
    """
    fandt = 10 / (1 + maalt * antal * 15)
    assert tj._naar_det(fandt, _linjer(antal), 6)


@pytest.mark.parametrize("antal", [4, 12, 30, 60, 120])
def test_der_drejes_ikke_naar_svaret_kommer_for_sent(antal):
    """Selv med den langsomste læsning, der er målt, skal svaret nå appen inden 30 s."""
    fandt = next(t / 10 for t in range(300, 0, -1) if tj._naar_det(t / 10, _linjer(antal), 6))
    assert fandt * (2 + 0.0042 * antal * 15) < 30


def test_en_anden_rapidocr_laeser_som_foer(monkeypatch):
    """Mangler trinene (en anden udgave end den låste), læses der uden retning."""
    class Gammel:
        def __call__(self, billede):
            return _Trin(boxes=[], txts=("mel",), scores=(0.9,))

    monkeypatch.setattr(tj, "_engine", Gammel())
    monkeypatch.setattr(tj, "_pixels", lambda img: img)
    res, vendt, drejet = tj.laes_opret(_Foto(90))
    assert (res.txts, vendt, drejet) == (("mel",), None, 0)


def test_kan_tiden_ikke_skoennes_laeses_billedet_alligevel(motor, monkeypatch):
    """Skønnet er kun et skøn. Fejler det, må det ikke koste læsningen."""
    motor()

    def nej(*a):
        raise ValueError("x")

    monkeypatch.setattr(tj, "_naar_det", nej)
    assert _laest(_Foto(90)) == (TEKST, 90)
