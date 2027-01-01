"""
Version og release notes følges ad — det er reglen fra CLAUDE.md, og den
håndhæves her: bumper man VERSION uden en changelog-post (eller omvendt),
fejler suiten, og så bygges der intet image.
"""
import os
import pathlib
import re
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault(
    "RULES_PATH",
    str(pathlib.Path(__file__).resolve().parents[1] / "data" / "allergens.yaml"),
)
os.environ.setdefault("COOKIE_SECURE", "0")

from fastapi.testclient import TestClient

from app.main import app
from app.version import VERSION


def test_version_endpoint_er_semver():
    with TestClient(app) as c:
        r = c.get("/api/version")
    assert r.status_code == 200
    assert r.json()["version"] == VERSION
    assert re.fullmatch(r"\d+\.\d+\.\d+", VERSION)


def _overskrifter() -> list[str]:
    with TestClient(app) as c:
        r = c.get("/api/changelog")
    assert r.status_code == 200
    return re.findall(r"^## (\d+\.\d+\.\d+)", r.text, re.M)


def test_changelog_har_post_for_denne_version():
    """Den mekaniske halvdel af reglen: ingen version uden nyheder."""
    assert VERSION in _overskrifter()


def test_nyeste_post_er_denne_version():
    """
    Substring-testen alene fangede ikke, at posten skal stå ØVERST —
    »Nyheder« viser nyeste først, så en post længere nede læses som
    gammel nyt.
    """
    assert _overskrifter()[0] == VERSION


def test_ingen_dublet_overskrifter():
    """
    Var i drift: to sektioner hed »## 0.16.0«, fordi en ændring blev
    udgivet uden versionsbump. Begge blev vist i »Nyheder«, og man kunne
    ikke se på versionsnummeret, om telefonen havde rettelsen.
    """
    h = _overskrifter()
    assert len(h) == len(set(h)), f"samme version står to gange: {h}"


def test_diagnostik_kraever_login():
    """Serversti, antal brugere og rå OFF-fejl er ikke offentlige."""
    with TestClient(app) as c:
        assert c.get("/api/diagnostik").status_code == 401


def test_diagnostik_viser_database_og_taellinger():
    from app.auth import hash_password
    from app.db import SessionLocal, default_household
    from app.models import User

    pw = "korrekt-hest-batteri-haefteklamme"
    with SessionLocal() as db:
        if not db.query(User).filter(User.email == "diag@example.dk").count():
            db.add(User(household_id=default_household(db).id, email="diag@example.dk",
                        name="Diag", password_hash=hash_password(pw), role="curator"))
            db.commit()
    with TestClient(app) as c:
        assert c.post("/api/auth/login",
                      json={"email": "diag@example.dk", "password": pw}).status_code == 200
        r = c.get("/api/diagnostik")
    assert r.status_code == 200
    d = r.json()
    assert d["database"]["motor"] == "sqlite"
    assert d["database"]["skrivbar"] is True
    assert isinstance(d["database"]["produkter"], int)
    assert "kan_naas" in d["off"]


def test_ingen_udgivelse_forsvinder_ud_af_changeloggen():
    """
    En post, der ALLEREDE er udgivet, må ikke kunne forsvinde.

    Skete 23. august 2026: en redigering af 0.23.0-posten slettede
    overskriften `## 0.22.0`, og de fire afsnit under den blev slugt af
    posten ovenover. Changeloggen påstod så, at kameraet og
    sprogoprydningen kom med 0.23.0 — mens 0.22.0, der kørte live hos
    familien, ingen post havde. `test_version_har_en_changelog_post`
    fangede det ikke, fordi den kun ser på den AKTUELLE version.

    Sammenligningen sker mod `origin/main` — ikke mod `HEAD`. Push til
    main ER udgivelsen (se CLAUDE.md), så det er dér, grænsen går mellem
    "familien har set posten" og "den ligger stadig kun her". En post,
    der er committet lokalt men aldrig skubbet, må gerne skrives om: det
    er stadig den samme, uudgivne ændring, og to poster om den ville
    fortælle familien om en tilstand, deres telefon aldrig har været i.
    Det skete konkret 3. september 2026, hvor 0.23.1's post blev afløst
    af 0.24.0's, fordi 0.23.1 aldrig blev skubbet.

    Findes `origin/main` ikke (frisk klon uden remote, eller en CI-kører
    med kun én commit), falder den tilbage til `HEAD` og er dermed mindst
    lige så streng som før. I CI, hvor HEAD ER den commit, der testes, er
    den en no-op — den er skrevet for at fange fejlen dér, hvor den
    laves: lokalt, før noget bliver skubbet.
    """
    import re
    import subprocess

    rod = pathlib.Path(__file__).resolve().parents[1]

    def versioner(tekst: str) -> set[str]:
        return set(re.findall(r"^## (\d+\.\d+\.\d+)", tekst, re.M))

    for ref in ("origin/main", "HEAD"):
        r = subprocess.run(["git", "show", f"{ref}:CHANGELOG.md"],
                           capture_output=True, text=True, cwd=rod)
        if r.returncode == 0:
            break
    else:
        pytest.skip("intet udgivet CHANGELOG.md at sammenligne med")

    foer = versioner(r.stdout)
    nu = versioner((rod / "CHANGELOG.md").read_text(encoding="utf-8"))
    tabt = foer - nu
    assert not tabt, (
        f"disse UDGIVNE versioner har mistet deres changelog-post: {sorted(tabt)}. "
        "En post, familien allerede har fået at se (altså skubbet til main), "
        "må ikke fjernes — og en slettet overskrift lader afsnittene "
        "nedenunder tilhøre den forkerte udgivelse."
    )


def test_siden_ved_selv_hvilken_version_den_er():
    """Ellers ville en åben app enten aldrig opdatere sig eller gøre det igen og igen (0.70.0)."""
    side = (pathlib.Path(__file__).resolve().parents[1] / "app/static/index.html").read_text(encoding="utf-8")
    assert re.findall(r"const SIDE_VERSION = '([^']+)';", side) == [VERSION]
