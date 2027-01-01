"""
»Mangler svar« (0.27.0): familiens arbejdsbunke fik en skærm.

Køen har ligget i databasen hele tiden; det nye er, hvad der siges om hver
vare, og at en vare kan tages af listen uden at blive afgjort. Adgangen
testes også her, fordi `/fjern` er en skriverute.
"""
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.auth import hash_password
from app.db import SessionLocal, default_household, init_db
from app.main import app
from app.matcher import ingredients_hash
from app.models import Product, ProductIngredient, ProductPhoto, ReviewItem, User, Verdict

PW = "korrekt-hest-batteri-haefteklamme"
UKENDT, LISTE, FOTO, AENDRET = (f"57000000008{n}" for n in ("01", "18", "25", "32"))
EANS = [UKENDT, LISTE, FOTO, AENDRET]
MAILS = {"koe-c@example.dk": "curator", "koe-b@example.dk": "contributor"}
A = "maelkeprotein,aeg"


def _ryd(db):
    for ean in EANS:
        for model in (Verdict, ReviewItem, ProductPhoto, ProductIngredient):
            for r in db.scalars(select(model).where(model.product_ean == ean)):
                db.delete(r)
        db.flush()
        if (p := db.get(Product, ean)) is not None:
            db.delete(p)
    db.commit()


@pytest.fixture
def klienter():
    init_db()
    with SessionLocal() as db:
        _ryd(db)
        hh = default_household(db).id
        for mail, rolle in MAILS.items():
            if not db.scalar(select(User).where(User.email == mail)):
                db.add(User(household_id=hh, email=mail, name=rolle,
                            password_hash=hash_password(PW), role=rolle))
        friskt = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
        db.add(Product(ean=LISTE, name="Med liste", ingredients_text="Mel, vand.",
                       source="off", fetched_at=friskt))
        db.add(Product(ean=FOTO, source="manual"))
        db.add(Product(ean=AENDRET, name="Ændret", ingredients_text="Mel, vand.",
                       source="off", fetched_at=friskt))
        db.commit()
    ud = {}
    for mail, rolle in MAILS.items():
        ud[rolle] = TestClient(app)
        assert ud[rolle].post("/api/auth/login",
                              json={"email": mail, "password": PW}).status_code == 200
    ud["anonym"] = TestClient(app)
    yield ud
    with SessionLocal() as db:
        _ryd(db)


def _scan(c, ean):
    r = c.get(f"/api/scan/{ean}?allergens={A}")
    assert r.status_code == 200
    return r.json()


def _koe(c):
    return {v["ean"]: v for v in c.get("/api/queue").json() if v["ean"] in EANS}


def _alle(state="free"):
    """Alt, husstanden tjekker for. Mindre er ikke et helt svar."""
    from app.models import Allergen, Profile, ProfileAllergen

    with SessionLocal() as db:
        prof = db.scalar(select(Profile).where(Profile.household_id == default_household(db).id))
        return {s: state for s in db.scalars(select(Allergen.slug).join(ProfileAllergen).where(
            ProfileAllergen.profile_id == prof.id, ProfileAllergen.active.is_(True)))}


def _ny_opskrift(db, tekst):
    p = db.get(Product, AENDRET)
    p.ingredients_text, p.ingredients_hash = tekst, ingredients_hash(tekst)
    db.commit()


def _foto(ean, slags):
    with SessionLocal() as db:
        db.add(ProductPhoto(household_id=default_household(db).id, product_ean=ean,
                            slags=slags, fil=f"{ean}_{slags}.jpg",
                            taget_at=dt.datetime(2026, 12, 3, 10)))
        db.commit()


def test_koen_siger_hvad_der_mangler(klienter):
    c = klienter["curator"]
    for ean in (UKENDT, LISTE, FOTO):
        _scan(c, ean)
    _foto(FOTO, "deklaration")
    koe = _koe(c)
    assert koe[UKENDT]["mangler"] == "ingrediensliste"
    assert koe[LISTE]["mangler"] == "bekraeftelse"
    assert [koe[e]["kan_goeres_nu"] for e in (UKENDT, LISTE, FOTO)] == [False, False, True]
    assert koe[FOTO]["mini_url"] and koe[UKENDT]["mini_url"] is None


def test_et_forsidefoto_er_ikke_nok(klienter):
    c = klienter["curator"]
    _scan(c, FOTO)
    _foto(FOTO, "front")
    v = _koe(c)[FOTO]
    assert v["mini_url"], "forsiden skal kunne ses, så varen kan kendes"
    assert v["kan_goeres_nu"] is False


def test_aendret_opskrift_kan_ikke_klares_fra_et_gammelt_billede(klienter):
    """Billedet kan være af den gamle pakke. Den farlige retning er at sige,
    at det er nok."""
    c = klienter["curator"]
    _scan(c, AENDRET)
    _foto(AENDRET, "deklaration")
    c.post(f"/api/products/{AENDRET}/confirm",
           json={"verdicts": {"maelkeprotein": "free", "aeg": "free"}})
    with SessionLocal() as db:
        _ny_opskrift(db, "Mel, vand, skummetmælkspulver, lupinmel.")
    _scan(c, AENDRET)
    v = _koe(c)[AENDRET]
    assert v["mangler"] == "opskrift_aendret"
    assert v["kan_goeres_nu"] is False


def test_fravalgt_allergen_holder_ikke_en_vare_paa_listen(klienter):
    """En gammel dom om et allergen, familien ikke længere tjekker for, må
    ikke holde varen fast — men den viser stadig, at opskriften er ændret,
    så et gammelt billede er heller ikke nok."""
    from app.models import Allergen, Profile, ProfileAllergen

    c = klienter["curator"]
    _scan(c, AENDRET)
    _foto(AENDRET, "deklaration")
    c.post(f"/api/products/{AENDRET}/confirm", json={"verdicts": {"lupin": "free"}})
    with SessionLocal() as db:
        _ny_opskrift(db, "Mel, vand, skummetmælkspulver, lupinmel.")
    _scan(c, AENDRET)

    def lupin(til):
        with SessionLocal() as db:
            prof = db.scalar(select(Profile).where(
                Profile.household_id == default_household(db).id))
            db.scalar(select(ProfileAllergen).join(Allergen).where(
                ProfileAllergen.profile_id == prof.id, Allergen.slug == "lupin")).active = til
            db.commit()

    assert _koe(c)[AENDRET]["mangler"] == "opskrift_aendret"
    lupin(False)
    try:
        v = _koe(c)[AENDRET]
        assert v["mangler"] == "bekraeftelse"
        assert v["kan_goeres_nu"] is False
    finally:
        lupin(True)


def test_svaret_paa_en_ukendt_vare_siger_om_den_kom_paa_listen(klienter):
    assert _scan(klienter["curator"], UKENDT)["gemt"] is True
    assert _scan(klienter["anonym"], UKENDT)["gemt"] is False


def test_koen_indeholder_ingen_dom(klienter):
    c = klienter["curator"]
    _scan(c, LISTE)
    assert not {"status", "result", "state", "allergens", "verdicts"} & set(_koe(c)[LISTE])


def test_en_bekraeftet_vare_forlader_listen(klienter):
    c = klienter["curator"]
    _scan(c, LISTE)
    c.post(f"/api/products/{LISTE}/confirm", json={"verdicts": _alle()})
    assert _scan(c, LISTE)["result"] == "safe"
    assert LISTE not in _koe(c)


def test_en_vare_bekraeftet_fra_et_billede_kommer_ikke_tilbage(klienter):
    """scan() køer en vare uden ingrediensliste ved HVERT opslag, og appen
    slår varen op igen lige efter »Gem dom«. Uden tastet tekst stod en grøn
    vare derfor straks under »Mangler svar« igen."""
    from app.matcher import State
    from app.models import Allergen, Profile, ProfileAllergen

    c = klienter["curator"]
    _scan(c, FOTO)
    _foto(FOTO, "deklaration")
    with SessionLocal() as db:
        prof = db.scalar(select(Profile).where(
            Profile.household_id == default_household(db).id))
        aktive = list(db.scalars(select(Allergen.slug).join(ProfileAllergen).where(
            ProfileAllergen.profile_id == prof.id, ProfileAllergen.active.is_(True))))
    assert len(aktive) > 1

    def bekraeft(slugs):
        assert c.post(f"/api/products/{FOTO}/confirm", json={
            "verdicts": {s: State.FREE.value for s in slugs}}).status_code == 200
        _scan(c, FOTO)

    bekraeft(aktive[1:])
    assert FOTO in _koe(c), "ét allergen er stadig ikke afgjort"
    bekraeft(aktive[:1])
    assert _koe(c)[FOTO]["mangler"] == "navn", "besvaret, men kan ikke søges frem"
    c.post(f"/api/products/{FOTO}/navn", json={"name": "Majs"})
    assert FOTO not in _koe(c)


def test_fjern_afgoer_intet_og_varen_kommer_igen(klienter):
    c = klienter["curator"]
    foer = _scan(c, LISTE)
    assert c.post(f"/api/queue/{LISTE}/fjern").status_code == 200
    assert LISTE not in _koe(c)
    with SessionLocal() as db:
        assert not db.scalars(select(Verdict).where(Verdict.product_ean == LISTE)).all()
    efter = _scan(c, LISTE)
    assert efter["result"] == foer["result"] == "unverified"
    assert LISTE in _koe(c), "en ny scanning skal sætte den på listen igen"
    # Den anden voksne kan have nået det først.
    for _ in range(2):
        assert c.post(f"/api/queue/{LISTE}/fjern").status_code == 200


def test_kun_familien_kan_fjerne(klienter):
    _scan(klienter["curator"], LISTE)
    assert klienter["anonym"].post(f"/api/queue/{LISTE}/fjern").status_code == 401
    assert klienter["contributor"].post(f"/api/queue/{LISTE}/fjern").status_code == 403
    assert LISTE in _koe(klienter["curator"])


def test_beskeden_om_en_ukendt_vare_passer_til_den_der_laeser_den(klienter):
    assert "Mangler svar" in _scan(klienter["curator"], UKENDT)["message"]
    for hvem in ("contributor", "anonym"):
        assert "Mangler svar" not in _scan(klienter[hvem], UKENDT)["message"], (
            f"{hvem} bliver sendt hen på en fane, der ikke findes for dem"
        )


def test_en_tekst_alene_tager_ikke_varen_af_listen(klienter):
    c = klienter["curator"]
    _scan(c, LISTE)
    c.post(f"/api/products/{LISTE}/confirm", json={"verdicts": {}, "ingredients_text": "Mel, vand, salt"})
    assert LISTE in _koe(c)
    # Heller ikke et halvt svar (0.35.0): varen står stadig under »Skal tjekkes«.
    c.post(f"/api/products/{LISTE}/confirm", json={"verdicts": {"maelkeprotein": "free"}})
    assert LISTE in _koe(c)
    c.post(f"/api/products/{LISTE}/confirm", json={"verdicts": _alle()})
    assert LISTE not in _koe(c)


def test_alt_under_skal_tjekkes_staar_ogsaa_paa_listen(klienter):
    """Familiens ønske: de to lister må ikke være uenige."""
    c, sag = klienter["curator"], ",".join(_alle())

    def skal_tjekkes():
        r = c.get(f"/api/soeg?status=uafklaret&limit=200&allergens={sag}").json()["varer"]
        return {v["ean"] for v in r if v["ean"] in EANS}

    # Ingen har scannet dem, mens de var logget ind.
    assert skal_tjekkes() == {LISTE, FOTO, AENDRET} == set(_koe(c))
    assert {v["tilfoejet"] for v in _koe(c).values()} == {False}, "en fremmed kan ikke fylde bunken"
    _scan(c, LISTE)
    assert _koe(c)[LISTE]["tilfoejet"] is True
    c.post(f"/api/products/{AENDRET}/confirm", json={"verdicts": {"maelkeprotein": "free"}})
    assert _koe(c)[AENDRET]["tilfoejet"] is True
    assert skal_tjekkes() == set(_koe(c))
    # En rød vare er afgjort, når det er et menneske, der har sagt det.
    c.post(f"/api/products/{AENDRET}/confirm", json={"verdicts": _alle("contains")})
    assert AENDRET not in _koe(c) and AENDRET not in skal_tjekkes()


def test_fjern_holder_ogsaa_en_vare_uden_post_ude(klienter):
    c = klienter["curator"]
    assert LISTE in _koe(c)
    c.post(f"/api/queue/{LISTE}/fjern")
    assert LISTE not in _koe(c)
    _scan(c, LISTE)
    assert LISTE in _koe(c)
    # Før 0.35.0 hed det »done«, og det gjorde en gemt tekst også. I tvivl: vis den.
    with SessionLocal() as db:
        db.scalar(select(ReviewItem).where(ReviewItem.product_ean == LISTE)).status = "done"
        db.commit()
    assert LISTE in _koe(c)
    c.post("/api/queue/5700000009999/fjern")
    assert "5700000009999" not in str(c.get("/api/queue").json())


def _slaa(slug, til):
    from app.models import Allergen, Profile, ProfileAllergen

    with SessionLocal() as db:
        prof = db.scalar(select(Profile).where(Profile.household_id == default_household(db).id))
        db.scalar(select(ProfileAllergen).join(Allergen).where(
            ProfileAllergen.profile_id == prof.id, Allergen.slug == slug)).active = til
        db.commit()


def _fjernede(c):
    return int(c.get("/api/queue").headers["X-Fjernet"])


@pytest.mark.parametrize("fra_foer", [False, True])
def test_en_fjernet_vare_kommer_igen_naar_der_tjekkes_for_noget_nyt(klienter, fra_foer):
    """Set i driften: syv varer manglede svar om nødder, stod under »Skal tjekkes«, og
    var ikke her, fordi de engang var fjernet, da de kun manglede en forside."""
    c = klienter["curator"]
    _slaa("noedder", False)
    _slaa("sesam", False)
    try:
        c.post(f"/api/products/{LISTE}/confirm", json={"verdicts": _alle()})
        c.post(f"/api/queue/{LISTE}/fjern")
        if fra_foer:        # som 0.35.0 skrev det: uden et aftryk
            with SessionLocal() as db:
                db.scalar(select(ReviewItem).where(ReviewItem.product_ean == LISTE)).reason = "maybe_hit"
                db.commit()
        # Den mangler intet, så »Vis dem igen« må ikke love, at den kommer.
        assert LISTE not in _koe(c) and _fjernede(c) == 0
        _slaa("noedder", True)
        assert _koe(c)[LISTE]["mangler"] == "bekraeftelse" and _fjernede(c) == 0
        # Fjernes den igen, med nødder ubesvaret, bliver den væk ...
        c.post(f"/api/queue/{LISTE}/fjern")
        assert LISTE not in _koe(c) and LISTE not in _koe(c) and _fjernede(c) == 1
        # ... til der er endnu et nyt spørgsmål.
        _slaa("sesam", True)
        assert LISTE in _koe(c)
    finally:
        _slaa("noedder", True)
        _slaa("sesam", True)


def test_fjernede_varer_kan_vises_igen(klienter):
    c = klienter["curator"]
    c.post(f"/api/queue/{LISTE}/fjern")
    c.post(f"/api/products/{AENDRET}/confirm", json={"verdicts": _alle()})
    c.post(f"/api/queue/{AENDRET}/fjern")
    _scan(c, UKENDT)
    c.post(f"/api/queue/{UKENDT}/fjern")
    assert _fjernede(c) == 2 and not {LISTE, AENDRET, UKENDT} & set(_koe(c)), "den besvarede tæller ikke"
    for hvem, kode in (("anonym", 401), ("contributor", 403)):
        assert klienter[hvem].post("/api/queue/gendan").status_code == kode
    assert c.post("/api/queue/gendan").json()["antal"] >= 2
    assert {LISTE, UKENDT} <= set(_koe(c)) and _fjernede(c) == 0
    assert AENDRET not in _koe(c), "den mangler ikke noget"


def test_en_gul_vare_staar_ogsaa_paa_listen(klienter):
    c = klienter["curator"]
    with SessionLocal() as db:
        _ny_opskrift(db, "Majs, naturligt aroma. Kan indeholde spor af mælk.")
    r = c.get(f"/api/scan/{AENDRET}?allergens=maelkeprotein").json()
    assert r["result"] == "caution"
    with SessionLocal() as db:
        for i in db.scalars(select(ReviewItem).where(ReviewItem.product_ean == AENDRET)):
            db.delete(i)
        db.commit()
    assert AENDRET in _koe(c)


def test_fjernet_besvaret_og_saa_aendret_kommer_paa_listen(klienter):
    c = klienter["curator"]
    c.post(f"/api/queue/{AENDRET}/fjern")
    c.post(f"/api/products/{AENDRET}/confirm", json={"verdicts": _alle(), "ingredients_text": "Mel"})
    assert AENDRET not in _koe(c)
    with SessionLocal() as db:
        _ny_opskrift(db, "Mel, vand, yoghurtkultur.")
    assert _koe(c)[AENDRET]["mangler"] == "opskrift_aendret"


def test_en_regel_der_er_taget_ud_vaelter_ikke_listen(klienter, monkeypatch):
    import app.main as m

    monkeypatch.setattr(m, "_active_slugs", lambda db, pid: ["maelkeprotein", "findes-ikke-mere"])
    assert klienter["curator"].get("/api/queue").status_code == 200


def test_spor_er_ikke_et_svar(klienter):
    """Siden kan ikke sende det, men ruten tager imod det, og gamle rækker har det."""
    c = klienter["curator"]
    c.post(f"/api/products/{LISTE}/confirm", json={"verdicts": {**_alle(), "maelkeprotein": "trace_risk"}})
    assert LISTE in _koe(c)


def test_listen_er_nyeste_foerst_og_har_loft_over_fremmede(klienter):
    c = klienter["curator"]
    eaner = [f"57000077{n:05d}" for n in range(35)]
    with SessionLocal() as db:
        for n, e in enumerate(eaner):
            db.add(Product(ean=e, name=f"Fremmed {n}", ingredients_text="Mel", source="off",
                           fetched_at=dt.datetime(2030, 1, 1) + dt.timedelta(hours=n)))
        db.commit()
    try:
        koe = c.get("/api/queue").json()
        assert [v["ean"] for v in koe if v["ean"] in eaner] == eaner[:4:-1]
        tider = [v["created_at"] for v in koe if v["mangler"] != "navn"]
        assert tider == sorted(tider, reverse=True)
    finally:
        with SessionLocal() as db:
            for e in eaner:
                db.delete(db.get(Product, e))
            db.commit()


def test_en_vare_bliver_paa_sin_plads_naar_den_aabnes(klienter):
    """Lagt ind med billeder, og ingen har slået dem op endnu. Den, man åbnede og gik tilbage
    fra, faldt ned under alle de andre og så ud til at være væk (0.57.0)."""
    c = klienter["curator"]
    eaner = [f"57000078{n:05d}" for n in range(5)]
    with SessionLocal() as db:
        hh = default_household(db).id
        for n, e in enumerate(eaner):
            db.add(Product(ean=e, navn_manuelt=f"Lagt ind {n}", source="manual"))
            db.flush()
            db.add(ProductPhoto(household_id=hh, product_ean=e, slags="deklaration", fil=f"{e}.jpg",
                                taget_at=dt.datetime(2026, 12, 17, 10, 0, n)))
        db.commit()

    def orden():
        return [(v["ean"], v["created_at"]) for v in c.get("/api/queue").json() if v["ean"] in eaner]
    try:
        foer = orden()
        assert [e for e, _ in foer] == eaner[::-1]
        _scan(c, eaner[3])
        _scan(c, eaner[0])
        assert orden() == foer, "at åbne en vare er ikke noget nyt"
        with SessionLocal() as db:
            db.add(ProductPhoto(household_id=hh, product_ean=eaner[0], slags="front", fil="ny.jpg",
                                taget_at=dt.datetime(2026, 12, 18)))
            db.commit()
        assert orden()[0][0] == eaner[0], "men det er et nyt billede"
    finally:
        with SessionLocal() as db:
            for e in eaner:
                for model in (ReviewItem, ProductPhoto):
                    for r in db.scalars(select(model).where(model.product_ean == e)):
                        db.delete(r)
                db.flush()
                db.delete(db.get(Product, e))
            db.commit()


def test_en_besvaret_vare_uden_navn_kan_kendes_og_navngives(klienter):
    c = klienter["curator"]
    c.post(f"/api/products/{FOTO}/confirm", json={"verdicts": _alle(), "ingredients_text": "Majs, vand " * 20})
    v = _koe(c)[FOTO]
    assert (v["mangler"], v["name"], v["mini_url"]) == ("navn", None, None)
    assert v["tekst"].startswith("Majs, vand") and len(v["tekst"]) <= 90
    _foto(FOTO, "front")
    assert "/foto/front/" in _koe(c)[FOTO]["mini_url"]
    c.post(f"/api/queue/{FOTO}/fjern")
    assert FOTO not in _koe(c)


def test_hver_vare_har_sin_hylde_og_det_uden_stregkode_staar_sidst(klienter):
    frugt = "99999000099901"
    with SessionLocal() as db:
        db.add(Product(ean=frugt, navn_manuelt="Prøvefrugt", source="manual"))
        db.commit()
    try:
        koe = klienter["curator"].get("/api/queue").json()
    finally:
        with SessionLocal() as db:
            db.delete(db.get(Product, frugt))
            db.commit()
    assert all(v["gruppe"] and isinstance(v["hylde_nr"], int) for v in koe)
    loese = {v["hylde_nr"] for v in koe if v.get("loes")}
    assert len(loese) == 1 and loese.pop() > max(v["hylde_nr"] for v in koe if not v.get("loes"))


def test_allergenerne_staar_i_den_samme_orden_alle_steder(klienter):
    """De kom i den orden, databasen gav dem, og den skiftede, når et blev slået til (0.57.0)."""
    from app.main import RULES, _i_orden
    from app.matcher import ORDEN

    assert list(RULES.allergens) == list(ORDEN), "giv et nyt allergen en plads i ORDEN"
    c = klienter["curator"]
    assert [a["slug"] for a in c.get("/api/allergens").json()] == list(ORDEN)
    profil = [a["slug"] for a in c.get("/api/profiles").json()[0]["allergens"]]
    assert profil == [s for s in ORDEN if s in profil]
    d = c.get(f"/api/scan/{LISTE}?allergens=tomat,soja,aeg,maelkeprotein").json()
    assert [a["slug"] for a in d["allergens"]] == ["maelkeprotein", "aeg", "soja", "tomat"]
    assert _i_orden(["ukendt", "tomat", "aeg", "tomat"]) == ["aeg", "tomat", "ukendt"]
