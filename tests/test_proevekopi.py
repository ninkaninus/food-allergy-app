"""Prøvekopien (scripts/proeveapp.sh) må aldrig kunne ramme andet end sig selv."""
import os
import pathlib
import subprocess
import sys

ROD = pathlib.Path(__file__).resolve().parents[1]


def test_proevedata_naegter_uden_for_proevekopien():
    for miljoe in ({"DATABASE_URL": "postgresql://drift"}, {"OFF_BASE_URL": "https://world.openfoodfacts.org"}):
        env = {**os.environ, "DATABASE_URL": "", "OFF_BASE_URL": "http://127.0.0.1:9", **miljoe}
        r = subprocess.run([sys.executable, str(ROD / "scripts/proevedata.py"), "x"], env=env, capture_output=True, text=True)
        assert r.returncode != 0 and "Intet er gjort" in r.stderr


def test_kopien_er_kun_til_computeren_selv_og_husker_intet():
    sh = (ROD / "scripts/proeveapp.sh").read_text(encoding="utf-8")
    assert '-p "127.0.0.1:$PORT:8000"' in sh and "--tmpfs /data" in sh and "DATABASE_URL" not in sh
    assert '--network "container:$NAVN"' in sh and "--host 127.0.0.1 --port 8001" in sh and sh.count(" -p ") == 1, "læseren er kun til kopien"
    data = (ROD / "scripts/proevedata.py").read_text(encoding="utf-8")
    assert "secrets.token_urlsafe" in data, "ingen faste adgangskoder i et offentligt repo"
