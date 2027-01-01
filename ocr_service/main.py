"""
OCR-tjeneste — pixels til tegn. Intet andet.

Kører i sin EGEN container, af tre grunde:

1. onnxruntime er native kode. Et segfault her må ikke tage web-appen
   og databasen med sig.
2. Web-appens image bliver ved med at være lille og hurtigt at rulle ud;
   modellerne (~800 MB) ligger for sig.
3. OCR er CPU-tungt og kan få sin egen begrænsning uden at sulte appen.

Tjenesten kender INTET til dansk orddannelse, allergener eller domme.
Den returnerer rå tekst og konfidens; al betydning lægges på i appen
(app/ocr.py: sektionsudklip, oprydning — og matcher.py: allergenerne).
Den grænse er med vilje: sikkerhedslogikken bor ét sted.
"""

from __future__ import annotations

import copy
import io
import math
import os
import threading
import time
import types
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, File, HTTPException, UploadFile
from PIL import Image, ImageOps

app = FastAPI(title="AllergiScan OCR", version="1.0.0")

MAX_SIDE = 3200          # samme normalisering som Tesseract-vejen i appen
_engine = None
_laas = threading.RLock()      # samme tråd må tage den igen, se _varm_op()


def _traade() -> int:
    """Et slag på tasten i .env må ikke slå læsningen ihjel i stilhed."""
    try:
        return max(1, int(os.getenv("OMP_NUM_THREADS") or 4))
    except ValueError:
        return 4



# Under dette er linjeklassifikatoren i tvivl, og RapidOCR vender ikke udsnittet.
CLS_SIKKER = 0.9
FORM = 2.0          # en linje er mindst så aflang, før den får lov at stemme
ANDEL = 0.7         # så stor en del af tekstlængden skal ligge på samme led
VENDT = 0.3         # og så stor en del af dén skal være vendt, før den står på hovedet
MIN_LINJER = 4      # færre linjer end det afgør ingenting


def retning(boxes, vendt) -> tuple[float, float] | None:
    """
    Hvilken vej læses teksten i billedet? Enhedsvektoren (dx, dy): (1, 0) er
    opret, (0, 1) er en pakke, der ligger en kvart omgang med uret, så linjerne
    læses nedad. None, når linjerne ikke er enige nok til at afgøre det.

    Hver linje stemmer med sin længde på den vej, den blev læst: RapidOCR
    lægger et højt, smalt udsnit ned, og linjeklassifikatoren vender det, der
    står på hovedet. Afgørelsen falder i to trin, fordi de to oplysninger ikke
    er lige gode:

      Leddet (vandret eller lodret) ses på boksenes form, og den tager ikke
      fejl. Mindst `ANDEL` af tekstlængden skal ligge på samme led.

      Fortegnet kommer fra klassifikatoren, og den er skæv: på en opret linje
      siger den næsten aldrig »180« med sikkerhed (målt 1,4 % af linjerne),
      men på en linje på hovedet siger den det langtfra altid. Derfor kræves
      ikke et flertal. Er `VENDT` af længden vendt, står teksten på hovedet.

    `vendt` er klassifikatorens (etiket, score) pr. boks.
    """
    if boxes is None or vendt is None or len(boxes) != len(vendt):
        return None
    vaegt, antal = [0.0] * 4, [0] * 4
    sx, sy = [0.0] * 4, [0.0] * 4
    for boks, (etiket, score) in zip(boxes, vendt):
        p = [(float(x), float(y)) for x, y in boks]
        # Samme regnestykke som RapidOCR's udsnit (get_rotate_crop_image):
        # er det mindst halvanden gang så højt som bredt, drejes det en kvart
        # omgang mod uret, og så læses linjen fra boksens top mod dens bund.
        # FORM ligger over de halvanden, så afrunding ikke kan snyde.
        bred = int(max(math.dist(p[0], p[1]), math.dist(p[2], p[3])))
        hoej = int(max(math.dist(p[0], p[3]), math.dist(p[1], p[2])))
        if not bred or not hoej or max(bred, hoej) < FORM * min(bred, hoej):
            continue                    # næsten kvadratisk: siger intet om retning
        til = p[3] if hoej > bred else p[1]
        dx, dy = til[0] - p[0][0], til[1] - p[0][1]
        laengde = math.hypot(dx, dy)
        if not laengde:
            continue
        if "180" in str(etiket) and float(score) > CLS_SIKKER:
            dx, dy = -dx, -dy
        # 0 = mod højre (opret), 1 = nedad, 2 = mod venstre, 3 = opad
        kvart = round(math.atan2(dy, dx) / (math.pi / 2)) % 4
        vaegt[kvart] += laengde
        antal[kvart] += 1
        sx[kvart] += dx
        sy[kvart] += dy
    led = 0 if vaegt[0] + vaegt[2] >= vaegt[1] + vaegt[3] else 1
    paa_led = vaegt[led] + vaegt[led + 2]
    if not paa_led or paa_led < ANDEL * sum(vaegt):
        return None
    kvart = led + 2 if vaegt[led + 2] >= VENDT * paa_led else led
    n = math.hypot(sx[kvart], sy[kvart])
    if antal[kvart] < MIN_LINJER or not n:
        return None
    return sx[kvart] / n, sy[kvart] / n


def drejning(vej) -> int:
    """Hvor mange grader pakken ligger drejet med uret: 0, 90, 180 eller 270."""
    if vej is None:
        return 0
    return round(math.atan2(vej[1], vej[0]) / (math.pi / 2)) % 4 * 90


def opret(boxes, vej):
    """
    Boksene, som de havde ligget, hvis teksten stod vandret.

    Bruges på det oprejste billede til at rette den hældning, der er tilbage:
    en pakke på siden holdes sjældent lige, og med ti graders hældning kommer
    en kort linje ellers efter den lange linje under den.

    Hjørnerne ordnes som detektoren gør det (øverst til venstre først, med
    uret), for i_spalter() måler linjehøjden på venstre kant.
    """
    if vej is None or boxes is None:
        return boxes
    dx, dy = vej
    ud = []
    for boks in boxes:
        q = sorted((dx * float(x) + dy * float(y), dx * float(y) - dy * float(x)) for x, y in boks)
        (ov, nv), (oh, nh) = sorted(q[:2], key=lambda p: p[1]), sorted(q[2:], key=lambda p: p[1])
        ud.append([ov, oh, nh, nv])
    return ud


def _afsnit(linjer: list[dict]) -> list[list[dict]]:
    """
    Linjerne samlet i afsnit, hvert afsnit oppefra og ned.

    Spaltehullet findes ikke altid: på en tæt etiket står ingredienslisten
    og næringstabellen med mindre luft imellem, end i_spalter() kræver, og så
    flettes de linje for linje. Men at to linjer hører sammen, kan ses uden
    at kende spalterne: den ene står lige under den anden, de er lige høje,
    og de begynder samme sted (eller er centreret om det samme).

    Hver linje får højst én efterfølger, den nærmeste.
    """
    def lige_under(a: dict, b: dict) -> float | None:
        h = max(a["hoejde"], b["hoejde"])
        if not 0.6 * b["hoejde"] < a["hoejde"] < 1.6 * b["hoejde"]:
            return None
        ned = (b["y"] + b["y2"]) / 2 - (a["y"] + a["y2"]) / 2
        if not 0.5 * h < ned < 1.8 * h:             # næste linje, ikke den efter
            return None
        faelles = min(a["x2"], b["x2"]) - max(a["x"], b["x"])
        if faelles < 0.5 * min(a["x2"] - a["x"], b["x2"] - b["x"]):
            return None
        if abs(a["x"] - b["x"]) > h and abs(a["midte"] - b["midte"]) > h:
            return None
        return ned

    linjer = sorted(linjer, key=lambda l: l["y"])
    n = len(linjer)
    naeste: list[int | None] = [None] * n
    forrige: list[int | None] = [None] * n
    par = sorted((ned, i, j) for i in range(n) for j in range(n)
                 if i != j and (ned := lige_under(linjer[i], linjer[j])) is not None)
    for _, i, j in par:                             # de nærmeste finder sammen først
        if naeste[i] is None and forrige[j] is None:
            naeste[i], forrige[j] = j, i

    ud = []
    for i in range(n):
        if forrige[i] is None:                      # afsnittets første linje
            ud.append([])
            while i is not None:
                ud[-1].append(linjer[i])
                i = naeste[i]
    return ud


def i_spalter(boxes, txts, afsnit: bool = False) -> list[str]:
    """
    Linjer i LÆSEREKKEFØLGE, ikke i højderækkefølge.

    Etiketter har næsten altid flere spalter, og OCR'en returnerer
    boksene sorteret efter position — så en tolinjers ingrediensliste i
    venstre spalte bliver flettet med opbevaringsteksten i højre:

        «Ingredienser:»            venstre
        «højst +5 °C.»             HØJRE, flettet ind
        «93 % grisekød, salt,»     venstre

    Efter fletningen kan appen hverken finde begyndelsen eller slutningen
    på ingredienslisten, og halvdelen af etiketten kommer med.

    Spalterne findes som huller i boksenes x-midtpunkter. Skævt
    fotograferede etiketter driver vandret ned ad billedet, så et fast
    lodret snit dur ikke — men midtpunkterne klumper stadig, og hullet
    mellem klumperne er stort i forhold til teksthøjden. Er der ikke et
    tydeligt hul, er det én spalte, og rækkefølgen står som den er.

    Med `afsnit` findes afsnittene først (_afsnit()), og de holdes samlet:
    et afsnit deles aldrig på to spalter, og dets linjer skrives i ét stræk.
    Uden det lander en linje i hele etikettens bredde i højre spalte og den
    korte linje under den i venstre, og så mangler ingredienslisten sin
    sidste linje. Det er kun slået til for pakker, der lå drejet
    (laeseorden()).
    """
    # boxes er et numpy-array; `not boxes` ville sammenligne elementvis.
    if boxes is None or len(boxes) < 4 or len(boxes) != len(txts):
        return list(txts)

    linjer = []
    for boks, txt in zip(boxes, txts):
        pts = [(float(p[0]), float(p[1])) for p in boks]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        # Linjehøjden er venstre kants længde, IKKE boksens højde. En skævt
        # fotograferet etiket giver hældende bokse, hvis boksehøjde er
        # dobbelt så stor som teksten — målt 103 px for en linje på 89.
        (x0, y0), (_, _), (_, _), (x3, y3) = pts[0], pts[1], pts[2], pts[3]
        hoejde = ((x3 - x0) ** 2 + (y3 - y0) ** 2) ** 0.5
        linjer.append({
            "txt": txt,
            "midte": (min(xs) + max(xs)) / 2,
            "x": min(xs),
            "x2": max(xs),
            "y": min(ys),
            "y2": max(ys),
            "hoejde": hoejde or (max(ys) - min(ys)),
        })

    if afsnit:
        for linjerne in _afsnit(linjer):
            midte = sum(l["midte"] for l in linjerne) / len(linjerne)
            for l in linjerne:
                l["midte"], l["afsnit"] = midte, linjerne   # afsnittet står ét sted

    median_hoejde = sorted(l["hoejde"] for l in linjer)[len(linjer) // 2] or 1
    bredde = max(l["midte"] for l in linjer) - min(l["midte"] for l in linjer)
    # Et spaltehul er både bredt i forhold til teksten OG i forhold til
    # etiketten. Begge krav skal med: kun det første splitter ernærings-
    # tabellers etiket/værdi-par, kun det andet misser smalle etiketter.
    graense = max(2.5 * median_hoejde, 0.12 * bredde)

    def side_om_side(a: list[dict], b: list[dict]) -> bool:
        """Rigtige spalter står ved siden af hinanden — altså overlapper
        de lodret. Gør de ikke det, er det ét afsnit over et andet, og et
        lodret snit ville stumpe teksten i stykker."""
        a0, a1 = min(l["y"] for l in a), max(l["y2"] for l in a)
        b0, b1 = min(l["y"] for l in b), max(l["y2"] for l in b)
        overlap = max(0.0, min(a1, b1) - max(a0, b0))
        mindste = min(a1 - a0, b1 - b0) or 1
        return overlap / mindste >= 0.4

    def del_op(gruppe: list[dict], dybde: int = 0) -> list[list[dict]]:
        if dybde >= 2 or len(gruppe) < 6:      # højst tre spalter
            return [gruppe]
        efter_x = sorted(gruppe, key=lambda l: l["midte"])
        bedst, bedst_hul = None, 0.0
        for i in range(3, len(efter_x) - 2):   # mindst 3 linjer i hver
            hul = efter_x[i]["midte"] - efter_x[i - 1]["midte"]
            if hul > bedst_hul:
                bedst, bedst_hul = i, hul
        if bedst is None or bedst_hul < graense:
            return [gruppe]
        venstre, hoejre = efter_x[:bedst], efter_x[bedst:]
        if not side_om_side(venstre, hoejre):
            return [gruppe]
        return del_op(venstre, dybde + 1) + del_op(hoejre, dybde + 1)

    spalter = del_op(linjer)
    spalter.sort(key=lambda s: min(l["midte"] for l in s))
    ud = []
    skrevet: set[int] = set()
    for spalte in spalter:
        for l in sorted(spalte, key=lambda l: l["y"]):
            # Uden afsnit er hver linje sit eget. Med afsnit skrives hele
            # afsnittet, første gang en af dets linjer står for tur.
            for x in l.get("afsnit", [l]):
                if id(x) not in skrevet:
                    skrevet.add(id(x))
                    ud.append(x["txt"])
    return ud


def laeseorden(boxes, txts, vendt=None, drejet: int = 0) -> list[str]:
    """
    Linjerne, som et menneske ville læse dem.

    Stod billedet opret fra begyndelsen, er det i_spalter() som altid. Blev
    det drejet opret først (`drejet`), rettes også hældningen, og afsnit holdes
    samlet. De to ting er kun slået til dér, fordi rækkefølgen på de fotos var
    tilfældig i forvejen; på oprette fotos ville de flytte linjer i hvert
    fjerde udklip, og dem har ingen set efter.
    """
    if not drejet:
        return i_spalter(boxes, txts)
    vej = retning(boxes, vendt)
    return i_spalter(opret(boxes, vej if drejning(vej) == 0 else None), txts, afsnit=True)


def engine():
    """Indlæses i baggrunden (se _varm_op): /healthz skal svare med det samme."""
    global _engine
    with _laas:
        if _engine is None:
            from rapidocr import RapidOCR

            # onnxruntime ser værtens kerner, ikke containerens loft. Uden
            # tallet her starter den for mange tråde, som så venter på
            # hinanden: målt 3,3 s mod 2,1 s pr. billede, med samme tekst ud.
            _engine = RapidOCR(
                params={"EngineConfig.onnxruntime.intra_op_num_threads": _traade()}
            )
    return _engine


# Sådan drejes et billede opret igen: PIL's ROTATE_90 er MOD uret.
_OPRET = {
    90: Image.Transpose.ROTATE_90,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_270,
}


_farver = ThreadPoolExecutor(3)


def _krymp(img, maal):
    """img.resize() med de tre farver hver for sig og på én gang: samme pixels, kortere tid."""
    return Image.merge("RGB", list(_farver.map(lambda f: f.resize(maal, Image.LANCZOS), img.split())))


def _pixels(img):
    import numpy as np

    return np.array(img)


def _find(billede):
    """
    Første halvdel af en læsning: hvor står linjerne, og hvilken vej vender de?

    Det er RapidOCR's egne trin (`RapidOCR.__call__` i 3.9.2), blot standset
    før genkendelsen, for resultatobjektet har ikke klassifikatorens svar, og
    det er dem, retningen ses på.

    Kalderen holder låsen.
    """
    eng = engine()
    ori = eng.load_img(billede)
    img, op = eng.preprocess_img(ori)
    eng.use_rec = False
    try:
        det, cls, rec, udsnit = eng.run_ocr_steps(img, op)
    finally:
        eng.use_rec = True
    return ori, op, det, cls, rec, udsnit


def _kopi(det):
    """RapidOCR regner i de bokse, den får. Så kan det samme fund bruges to gange."""
    ny = copy.copy(det)
    ny.boxes = copy.deepcopy(det.boxes)
    return ny


def _orden(bredder) -> list[int]:
    """Smalleste først, med RapidOCR's eget kald: to lige brede skal ligge, som de lå der."""
    import numpy as np

    return [int(i) for i in np.argsort(np.array(bredder))]


def _tegn(udsnit, kun):
    """
    Kun de portioner, der har en af linjerne `kun` i sig; resten bliver tom tekst.
    Hele portioner, delt som RapidOCR deler dem: en linje fyldes op til den bredeste i
    sin portion, så alene kunne den blive læst en anelse anderledes.
    """
    eng = engine()
    n = eng.text_rec.rec_batch_num
    orden = _orden([u.shape[1] / float(u.shape[0]) for u in udsnit])
    txts, scores = [""] * len(udsnit), [0.0] * len(udsnit)
    for k in range(0, len(orden), n):
        portion = orden[k:k + n]
        if kun.isdisjoint(portion):
            continue
        r = eng.recognize_txt([udsnit[i] for i in portion])
        for i, t, s in zip(portion, r.txts, r.scores):
            txts[i], scores[i] = t, s
    r.txts, r.scores, r.imgs = tuple(txts), tuple(scores), list(udsnit)
    r.word_results = (None,) * len(txts)
    return r


IGEN_UNDER = 0.85       # en linje, der er læst dårligere end det, prøves en gang til
IGEN_MINDST = 0.85      # og kun en sikker læsning får lov at afløse den første
IGEN_HOEJST = 24       # linjer. Flere usikre end det er et dårligt billede, og appen venter højst 30 sekunder
IGEN_TID = 4.0          # sekunder pr. gang, og slet ikke efter IGEN_SENEST fra billedet kom. Et stort, sløret eller
IGEN_SENEST = 15.0      # stribet billede tog ellers 43 sekunder i stedet for 10, og så går appen til reservelæseren
_kom = 0.0              # hvornår billedet kom (time.monotonic), se ocr(). Kalderen holder låsen
TAG_AF = (0.22, 0.14, 0.30)   # så meget klippes der af linjens over- og underkant. 0,22 klarer næsten alle
HUL = "\x00hul"         # en linje, der er set, men ikke kan læses. Forlader aldrig denne fil


def _laes_igen(eng, udsnit, rec, kun=None) -> None:
    """
    En linje, RapidOCR er usikker på (under `text_score`), smider den væk uden et ord. Målt på
    et glas marmelade: »20 % stikkelsbær, 10 % vand, koncentreret« var væk, midt i listen, og
    svaret var alligevel 92 % sikkert (0.75.0). På en skæv eller buet etiket rummer linjens
    udsnit også lidt af naboerne, og det er dét, der driller: klippet smallere læses den.

    De usikre læses derfor igen, smallere. Målt på 192 fotos: »etika m y   t  ( APA)« blev til
    »etikka, … (sisältää SINAPPIA)«, altså sennep, og 0,49 til 0,98. En linje, der stadig ikke
    kan læses, bliver til HUL, så det kan siges, HVOR der mangler noget. På de 192 gik intet
    rigtigt fund tabt, og to falske forsvandt (»Crawn« lignede rejer).
    """
    if rec.txts is None or len(rec.txts) != len(udsnit):
        return
    txts, scores = list(rec.txts), [float(s) for s in rec.scores]
    usikre = [i for i, u in enumerate(udsnit)
              if (kun is None or i in kun) and scores[i] < IGEN_UNDER and u.shape[1] >= 3 * u.shape[0]]
    bedst: dict[int, tuple[float, str]] = {}
    proev = sorted(usikre, key=lambda i: -udsnit[i].shape[1])[:IGEN_HOEJST]
    til = min(time.monotonic() + IGEN_TID, _kom + IGEN_SENEST if _kom else math.inf)
    for af in TAG_AF:
        proev = [i for i in proev if bedst.get(i, (0.0, ""))[0] < IGEN_MINDST and int(udsnit[i].shape[0] * af)]
        if not proev:
            break
        for k in range(0, len(proev), 6):       # lidt ad gangen, så der kan holdes op
            if time.monotonic() > til:
                break
            nu = proev[k:k + 6]
            smalle = [udsnit[i][int(udsnit[i].shape[0] * af):udsnit[i].shape[0] - int(udsnit[i].shape[0] * af)] for i in nu]
            ny = eng.recognize_txt(smalle)
            for i, t, s in zip(nu, ny.txts, ny.scores):
                if t.strip() and float(s) > bedst.get(i, (0.0, ""))[0]:
                    bedst[i] = (float(s), t)
    for i in usikre:
        s, t = bedst.get(i, (0.0, ""))
        if s >= IGEN_MINDST:
            txts[i], scores[i] = t, s
        elif scores[i] < eng.text_score or not txts[i].strip():
            txts[i], scores[i] = HUL, 1.0       # 1.0: så beholder RapidOCR boksen, og den regnes om
    rec.txts, rec.scores = tuple(txts), tuple(scores)


def _uden_huller(res, vendt):
    """Tager HUL ud igen. Boksene ligger i `res.huller`, så intet andet skal kende til dem."""
    txts = list(res.txts or ())
    res.huller = [[(float(x), float(y)) for x, y in b] for b, t in zip(res.boxes, txts) if t == HUL] if HUL in txts else []
    if res.huller:
        med = [i for i, t in enumerate(txts) if t != HUL]
        if vendt is not None and len(vendt) == len(txts):
            vendt = [vendt[i] for i in med]
        res.boxes = res.boxes[med] if hasattr(res.boxes, "shape") else [res.boxes[i] for i in med]
        res.txts, res.scores = tuple(txts[i] for i in med), tuple(res.scores[i] for i in med)
    return res, vendt


def huller(res, vendt, drejet: int) -> list[int]:
    """
    Foran hvilke linjer i laeseorden() mangler der en? Kun huller, der ligger i teksten: lige
    over eller under en læst linje, og på højde med den. Resten er streger og mønster på pakken.
    """
    bokse = [[(float(x), float(y)) for x, y in b] for b in (res.boxes if res.txts else ())]

    def maal_(b):
        xs, ys = [p[0] for p in b], [p[1] for p in b]
        return min(xs), max(xs), (min(ys) + max(ys)) / 2, math.dist(b[0], b[3]), _midte(b)

    alle = [maal_(b) for b in bokse]
    ud_bokse = []
    for h in getattr(res, "huller", None) or ():
        x0, x1, y, hoej, midte = maal_(h)
        if any(_i_firkant(midte, b) for b in bokse) or x1 - x0 < 5 * hoej:
            continue
        if any(0.6 < hoej / (k[3] or 1) < 1.8 and abs(k[2] - y) < 2.2 * max(hoej, k[3])
               and min(x1, k[1]) - max(x0, k[0]) > 0.5 * (x1 - x0) for k in alle):
            ud_bokse.append(h)
    if not ud_bokse:
        return []
    # Rækkefølgen findes med hullerne i, men TEKSTEN er den samme som uden: et hul må ikke flytte en linje.
    n = len(bokse)
    uden = laeseorden(bokse, [str(i) for i in range(n)], vendt, drejet)
    med = laeseorden(bokse + ud_bokse, [str(i) for i in range(n + len(ud_bokse))],
                     None if vendt is None else [*vendt, *[("0", 0.0)] * len(ud_bokse)], drejet)
    plads = {t: i for i, t in enumerate(uden)}
    ud = []
    for i, t in enumerate(med):
        if int(t) >= n:
            foer = next((x for x in reversed(med[:i]) if int(x) < n), None)
            ud.append(0 if foer is None else plads[foer] + 1)
    return sorted(ud)


def _genkend(fundet, kun=None):
    """
    Anden halvdel: tegnene. Returnerer RapidOCR's resultat og klassifikatorens
    svar for de linjer, der er tilbage i det. `kun`: numrene på de linjer, der skal bruges.
    """
    eng = engine()
    ori, op, det, cls, rec, udsnit = fundet
    if cls.img_list is not None:                # None: detektoren fandt ingenting
        rec = eng.recognize_txt(cls.img_list) if kun is None else _tegn(cls.img_list, kun)
        try:
            _laes_igen(eng, cls.img_list, rec, kun)
        except Exception as e:      # den første læsning gælder stadig
            print(f"de usikre linjer blev ikke læst igen: {type(e).__name__}", flush=True)
    vendt = None
    if rec.txts is not None and cls.cls_res is not None and len(cls.cls_res) == len(rec.txts):
        # build_final_output() smider tomme og usikre linjer væk; de samme
        # skal ud her, ellers passer svarene ikke til boksene.
        vendt = [c for c, t, s in zip(cls.cls_res, rec.txts, rec.scores)
                 if t.strip() and s >= eng.text_score]
    res = eng.build_final_output(ori, _kopi(det), cls, rec, udsnit, op)
    if vendt is not None and len(vendt) != len(res.txts or ()):
        vendt = None
    return _uden_huller(res, vendt)


def _i_firkant(punkt, boks) -> bool:
    """Ligger punktet i boksen? Boksen er konveks, så punktet skal ligge på
    samme side af alle fire kanter."""
    side = 0.0
    for i in range(4):
        (x0, y0), (x1, y1) = boks[i], boks[(i + 1) % 4]
        k = (x1 - x0) * (punkt[1] - y0) - (y1 - y0) * (punkt[0] - x0)
        if k and side and (k > 0) != (side > 0):
            return False
        side = k or side
    return True


def _flytter(drejet: int, stoerrelse):
    """Et punkt i billedet, som det kom, flyttet til det oprejste."""
    b, h = stoerrelse
    return {90: lambda x, y: (y, b - x), 180: lambda x, y: (b - x, h - y), 270: lambda x, y: (h - y, x)}[drejet]


def _midte(boks):
    return sum(p[0] for p in boks) / 4, sum(p[1] for p in boks) / 4


def _mangler(fundet, res, drejet: int, stoerrelse) -> set[int]:
    """Numrene på de linjer i den første læsning, den oprejste intet har på stedet for."""
    ori, op, det, cls, rec, _ = fundet
    # Uden tegn giver RapidOCR kun boksene tilbage, målt på det hele billede.
    foer = engine().build_final_output(ori, _kopi(det), cls, rec, [], op).boxes
    bokse = [[(float(x), float(y)) for x, y in b] for b in (res.boxes if res.txts else ())]
    midter, flyt = [_midte(k) for k in bokse], _flytter(drejet, stoerrelse)
    ud = set()
    for i, boks in enumerate(foer):
        boks = [flyt(float(x), float(y)) for x, y in boks]
        if not (any(_i_firkant(_midte(boks), k) for k in bokse) or any(_i_firkant(m, boks) for m in midter)):
            ud.add(i)
    return ud


def _flet(res, vendt, foer, drejet: int, stoerrelse):
    """
    Den oprejste læsning, plus de linjer, kun den første læsning fandt.

    Detektoren finder flere linjer i det oprejste billede, men ikke altid de
    samme. Målt på 53 fotos af pakker på siden: i 19 havde læsningen på tværs
    en linje, den oprejste ikke havde — de fleste løse tal og bogstaver, men
    én stod midt i en ingrediensliste og havde mandelsmør i. At dreje billedet
    må ikke koste en linje, den gamle læsning havde.

    En linje hentes ind, når den oprejste læsning intet har på samme sted:
    ingen af dens bokse rummer linjens midtpunkt, og linjen rummer ingen af
    deres. `stoerrelse` er (bredde, højde) på billedet, FØR det blev drejet.
    """
    bokse = [[(float(x), float(y)) for x, y in b] for b in (res.boxes if res.txts else ())]
    tekster, scores = list(res.txts or ()), [float(s) for s in (res.scores or ())][:len(bokse)]
    svar = list(vendt) if vendt is not None and len(vendt) == len(bokse) else [("0", 0.0)] * len(bokse)
    # Et hul i den oprejste er væk igen, hvis den første læsning har linjen: se huller().
    huller_ = getattr(res, "huller", [])
    if foer is None or not foer.txts:
        return types.SimpleNamespace(boxes=bokse, txts=tekster, scores=scores, huller=huller_), svar

    flyt = _flytter(drejet, stoerrelse)
    midter = [_midte(k) for k in bokse]
    oprejst = len(bokse)
    for boks, tekst, score in zip(foer.boxes, foer.txts, foer.scores):
        boks = [flyt(float(x), float(y)) for x, y in boks]
        midte = _midte(boks)
        if any(_i_firkant(midte, k) for k in bokse[:oprejst]) or any(_i_firkant(m, boks) for m in midter):
            continue
        # Hjørnerne i detektorens orden, som opret() også gør det.
        q = sorted(boks)
        (ov, nv), (oh, nh) = sorted(q[:2], key=lambda p: p[1]), sorted(q[2:], key=lambda p: p[1])
        bokse.append([ov, oh, nh, nv])
        tekster.append(tekst)
        scores.append(float(score))
        svar.append(("0", 0.0))
    return types.SimpleNamespace(boxes=bokse, txts=tekster, scores=scores, huller=huller_), svar


SENEST = 23.5       # sekunder. Appen venter højst 30 og går derefter til reservelæseren.
# Lavere går ikke: så blev pakker, der før blev drejet, liggende på siden (10 s for første
# læsning svarer til højst 23,3 her). Højere heller ikke: skønnet er målt op til 16 % for
# lavt på en tæt etiket, og så er 23,5 blevet til 27.
# Så meget tager det at læse tegnene, målt i den tid, det tog at finde linjerne, for hver
# gang linjerne er lige så brede, som de er høje. Målt til 0,0019-0,0034 på rigtige
# drejede fotos med en halv, en og to kerner, og op til 0,0042 på en optaget maskine.
TEGN = 0.0035


def _naar_det(fandt: float, udsnit, portion: int) -> bool:
    """
    Er der tid til at dreje billedet og læse det, når linjerne tog `fandt` sekunder at finde?

    Linjerne skal findes én gang til, og så skal tegnene læses. Det sidste kan tage fra
    en brøkdel til fire gange så lang tid som det første, så tiden alene siger for lidt:
    en etiket med få linjer kan nås på en langsom server, en tæt en kan ikke altid.
    """
    b = sorted(u.shape[1] / float(u.shape[0]) for u in udsnit or ())
    # RapidOCR fylder hver portion op til den bredeste i den, og til mindst 320 x 48.
    bredde = sum(len(p) * max(p[-1], 320 / 48) for p in (b[i:i + portion] for i in range(0, len(b), portion)))
    return fandt * (2 + TEGN * bredde) <= SENEST


def laes_opret(img):
    """
    Læs billedet. Ligger pakken på siden eller på hovedet, drejes BILLEDET
    opret og læses igen. Returnerer (resultat, klassifikatorens svar, hvor
    mange grader billedet blev drejet).

    PP-OCR læser godt nok linjer på tværs, men dårligere: målt på 40 oprette
    fotos, drejet en kvart omgang, genfandt den 85 % af ordene, og på hovedet
    63 %. Og linjerne kom i billedets rækkefølge, så ingredienslisten stod FØR
    »Ingredienser:«, hvor appen klipper den væk. Sådan blev et jordbær overset.

    Retningen ses på detektorens bokse og klassifikatorens svar (retning()),
    før tegnene læses. Oprette fotos, de fleste, læses derfor præcis som før
    og på samme tid. I et foto af en pakke på siden findes linjerne to gange:
    som det kom, og oprejst. Tegnene læses i det oprejste, og fra billedet, som
    det kom, hentes kun de linjer, den oprejste ikke har (_mangler(), _flet()).

    Efter drejningen stemmes der igen. Står teksten stadig ikke opret, tog den
    første afstemning fejl, og så gælder læsningen af billedet, som det kom: i
    tvivl skal en god læsning ikke vendes på hovedet.

    Kalderen holder låsen.
    """
    try:
        start = time.monotonic()
        fundet = _find(_pixels(img))
        drejet = drejning(retning(fundet[2].boxes, fundet[3].cls_res))
        # Er serveren meget optaget, er en læsning på tværs bedre end en, der kommer for sent.
        fandt = time.monotonic() - start
        try:
            if drejet and not _naar_det(fandt, fundet[3].img_list, engine().text_rec.rec_batch_num):
                print(f"drejer ikke ({drejet}°): det tog for lang tid at finde linjerne", flush=True)
                drejet = 0
        except Exception as e:      # et skøn må ikke koste læsningen
            print(f"kunne ikke skønne tiden: {type(e).__name__}", flush=True)
        if drejet:
            # Den oprejste FØRST. Af billedet, som det kom, læses kun de linjer, den
            # oprejste ikke har; før blev alle læst to gange, og næsten alt kasseret.
            try:
                igen = _find(_pixels(img.transpose(_OPRET[drejet])))
                if drejning(retning(igen[2].boxes, igen[3].cls_res)) == 0:
                    res, vendt = _genkend(igen)
                    try:
                        kun = _mangler(fundet, res, drejet, img.size)
                        foer = _genkend(fundet, kun)[0] if kun else None
                    except Exception as e:      # hellere læse dem alle to gange end tabe en
                        print(f"læser alle linjer igen: {type(e).__name__}", flush=True)
                        foer = _genkend(fundet)[0]
                    return *_flet(res, vendt, foer, drejet, img.size), drejet
                print(f"teksten så drejet ud ({drejet}°), men stod ikke opret bagefter", flush=True)
            except Exception as e:
                # Så gælder billedet, som det kom. En fejl her må ikke koste det.
                print(f"den oprejste læsning fejlede: {type(e).__name__}", flush=True)
        return *_genkend(fundet), 0
    except AttributeError as e:
        # En anden RapidOCR end den, requirements.txt låser. Læs som før:
        # hellere en pakke på siden læst dårligt end ingen læsning.
        print(f"retningen kan ikke måles med denne RapidOCR: {e}", flush=True)
        return engine()(_pixels(img)), None, 0


NAER_UNDER = 90.0     # %. 146 af 151 rigtige etiketter læses sikrere end det.


def _sikker(res) -> float:
    s = [float(x) for x in (res.scores or [])]
    return round(100 * sum(s) / len(s), 1) if s else 0.0


def etiketten(bokse, stoerrelse) -> tuple[int, int, int, int] | None:
    """
    Udsnittet med den største samling linjer. To linjer hører sammen, når der er under
    halvanden linjehøjde imellem dem: datoen på låget og prisen på hylden er ikke med.
    None, når der ikke er noget at vinde: den fylder allerede det hele.
    """
    B, H = stoerrelse
    r = [(min(p[0] for p in b), min(p[1] for p in b), max(p[0] for p in b), max(p[1] for p in b)) for b in bokse]
    if len(r) < 3:
        return None
    luft = 1.5 * sorted(k[3] - k[1] for k in r)[len(r) // 2]
    gruppe = list(range(len(r)))

    def rod(i: int) -> int:
        while gruppe[i] != i:
            i = gruppe[i]
        return i

    for i, a in enumerate(r):
        for j, b in enumerate(r[:i]):
            if max(a[0], b[0]) - min(a[2], b[2]) < luft and max(a[1], b[1]) - min(a[3], b[3]) < luft:
                gruppe[rod(i)] = rod(j)
    samlet: dict[int, list] = {}
    for i, k in enumerate(r):
        samlet.setdefault(rod(i), []).append(k)
    k = max(samlet.values(), key=lambda g: sum(x[2] - x[0] for x in g))
    ud = (int(max(0, min(x[0] for x in k) - luft)), int(max(0, min(x[1] for x in k) - luft)),
          int(min(B, max(x[2] for x in k) + luft)), int(min(H, max(x[3] for x in k) + luft)))
    b, h = ud[2] - ud[0], ud[3] - ud[1]
    return ud if b > 50 and h > 50 and b * h < 0.7 * B * H else None


def naerlaes(img, res, drejet: int, brugt: float):
    """
    Er læsningen dårlig, så klip etiketten ud, og læs den for sig (0.56.0). RapidOCR gør
    billedet mindre, før den leder efter linjer, og en lille etiket på et glas midt i et
    stort billede blev til volapyk (85 %): »hasselntter palla,. festtrecerat nkaopulver«.
    Klippet ud: »hasselnötter, palmolja*, 7,5 % fettreducerat kakaopulver*« (91 %).

    Kun de dårlige: på 112 gode blev det ikke bedre, og på én forsvandt mælken. Derfor
    giver ocr() også altid BEGGE læsninger videre. Kalderen holder låsen.
    """
    if not res.txts or _sikker(res) >= NAER_UNDER or brugt * 2.5 > SENEST:
        return None
    try:
        opret_ = img.transpose(_OPRET[drejet]) if drejet else img
        k = etiketten([[(float(x), float(y)) for x, y in b] for b in res.boxes], opret_.size)
        if k is None:
            return None
        klip = opret_.crop(k)
        f = min(3.0, 2400 / max(klip.size))
        if f > 1:
            klip = _krymp(klip, (int(klip.width * f), int(klip.height * f)))
        ny = laes_opret(klip)
        return ny if ny[0] is not None and ny[0].txts else None
    except Exception as e:      # den første læsning gælder stadig
        print(f"nærlæsningen fejlede: {type(e).__name__}", flush=True)
        return None


def maal(res, stoerrelse) -> list[dict]:
    """
    Hvor stor er hver linje, og hvor står den? Dele af billedet, de største først. Appen finder
    navnet på en forside med det (app/stortnavn.py); her er det kun tal.
    """
    B, H = stoerrelse
    ud = []
    for b, t, s in zip(res.boxes, res.txts, res.scores or [0.0] * len(res.txts)):
        p = [(float(x), float(y)) for x, y in b]
        ud.append({"t": t, "s": round(float(s), 2),
                   "h": round((math.dist(p[0], p[3]) + math.dist(p[1], p[2])) / 2 / H, 4),
                   "b": round((math.dist(p[0], p[1]) + math.dist(p[2], p[3])) / 2 / B, 4),
                   "x": round(sum(q[0] for q in p) / 4 / B, 4), "y": round(sum(q[1] for q in p) / 4 / H, 4)})
    return sorted(ud, key=lambda l: -l["h"])[:40]


@app.on_event("startup")
def _varm_op() -> None:
    """Det første billede efter en genstart skal ikke betale for modellerne."""
    def varm():
        try:
            import numpy as np

            # Låsen holdes hele vejen: motoren gemmer sin skalering på sig
            # selv, og et billede midt i opvarmningen kunne få den forkerte.
            with _laas:
                engine()(np.full((400, 400, 3), 255, np.uint8))
        except Exception as e:          # næste kald prøver selv igen
            print(f"opvarmning fejlede: {e}", flush=True)

    threading.Thread(target=varm, daemon=True).start()


# Kun det, en telefon sender. Pillow kan åbne over fyrre slags, og de sjældne er dem, der
# oftest har haft sikkerhedshuller. En JPEG med to billeder i (MPO) åbnes som JPEG.
BILLEDTYPER = ("JPEG", "PNG", "WEBP")

@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/klar")
def klar():
    """Er modellerne indlæst? Sker af sig selv lige efter opstart."""
    return {"klar": _engine is not None}


@app.post("/ocr")
def ocr(image: UploadFile = File(...)):
    # `def`, ikke `async def`: læsningen er ren CPU, og som async stod hele
    # tjenesten stille imens — også /healthz.
    data = image.file.read()
    if len(data) > 12 * 1024 * 1024:
        raise HTTPException(413, "Billedet er for stort (max 12 MB).")
    try:
        img = Image.open(io.BytesIO(data), formats=BILLEDTYPER)
    except Exception as e:
        return {"ok": False, "error": f"Kunne ikke læse billedet: {e}"}

    # EXIF-rotation skal med — telefoner gemmer stående billeder liggende.
    # Ligger PAKKEN på siden i billedet, klares det i laes_opret().
    img = ImageOps.exif_transpose(img).convert("RGB")
    w, h = img.size
    if max(w, h) > MAX_SIDE:
        f = MAX_SIDE / max(w, h)
        img = _krymp(img, (int(w * f), int(h * f)))

    t0 = time.time()
    try:
        with _laas:         # én ad gangen; motoren tåler ikke to
            global _kom
            _kom = time.monotonic()
            res, vendt, drejet = laes_opret(img)
            naer = naerlaes(img, res, drejet, time.time() - t0) if res else None
    except Exception as e:
        return {"ok": False, "error": f"OCR fejlede: {e}"}

    if not res or not res.txts:
        return {"ok": True, "text": "", "confidence": 0.0, "linjer": 0,
                "engine": "rapidocr", "sekunder": round(time.time() - t0, 2)}

    tekst, sikker, linjer = "\n".join(laeseorden(res.boxes, res.txts, vendt, drejet)), _sikker(res), len(res.txts)
    mere, valgt = "", (res, vendt, drejet)
    if naer is not None:
        n, n_vendt, n_drejet = naer
        mere = "\n".join(laeseorden(n.boxes, n.txts, n_vendt, n_drejet))
        # Den bedste er teksten. Den anden følger med, så intet, den fandt, bliver væk.
        if _sikker(n) > sikker and len(mere) >= 0.5 * len(tekst):
            # Færre linjer end før: så mangler der måske noget, og så er den ikke blevet sikrere.
            sikker = _sikker(n) if len(n.txts) >= linjer else sikker
            tekst, mere, linjer, valgt = mere, tekst, len(n.txts), naer
    try:
        mangler = huller(*valgt)
    except Exception as e:          # hellere teksten uden mærker end ingen tekst
        print(f"hullerne kunne ikke placeres: {type(e).__name__}", flush=True)
        mangler = []
    return {
        "ok": True,
        "mere": mere,
        # Numre på de linjer i `text`, som der mangler en linje FORAN. Der står ikke noget i teksten.
        "huller": mangler,
        "maal": maal(res, img.size[::-1] if drejet in (90, 270) else img.size),
        # Linjer adskilt med newline: appens sektionsudklip og oprydning
        # regner med linjeskift, præcis som Tesseracts output.
        "text": tekst,
        "confidence": sikker,
        "linjer": linjer,
        "engine": "rapidocr",
        "drejet": drejet,       # grader med uret, pakken lå; appen bruger det ikke
        "sekunder": round(time.time() - t0, 2),
    }
