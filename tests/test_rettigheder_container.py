"""Containerne har kun de rettigheder, de bruger (0.43.2)."""
import pathlib

import pytest
import yaml

import app.main as m

ROD = pathlib.Path(__file__).resolve().parents[1]
TJENESTER = yaml.safe_load((ROD / "docker-compose.yml").read_text(encoding="utf-8"))["services"]


@pytest.mark.parametrize("navn", ["allergiscan", "ocr", "postgres"])
def test_ingen_saerlige_rettigheder(navn):
    t = TJENESTER[navn]
    assert t["cap_drop"] == ["ALL"] and "cap_add" not in t and "privileged" not in t
    assert t["security_opt"] == ["no-new-privileges:true"] and t["read_only"] is True
    graense = t["deploy"]["resources"]["limits"]
    assert graense["memory"] and graense["pids"]
    # De to slags lofter må ikke blandes: så afviser Compose hele filen, og intet starter.
    assert "mem_limit" not in t and "pids_limit" not in t


def test_docker_kan_ikke_styres_indefra():
    for navn, t in TJENESTER.items():
        assert not any("docker.sock" in str(v) for v in t.get("volumes", [])), navn


def test_appen_starter_ikke_hvis_den_ikke_kan_gemme(monkeypatch, tmp_path):
    m._kan_skrive()
    assert not list(m.DATA_DIR.glob(".proeve-*")), "den rydder op efter sig"

    def nej(self, data):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(pathlib.Path, "write_bytes", nej)
    with pytest.raises(RuntimeError, match="kan ikke skrive"):
        m._kan_skrive()


def test_serverens_egne_adresser_kan_ikke_blive_offentlige():
    assert "docker-compose.override.yml" in (ROD / ".gitignore").read_text(encoding="utf-8").splitlines()


def test_flere_familier_er_lukket_til_serveren_selv_aabner():
    """Repoet er offentligt og udgives af sig selv: en ny udgave må ikke åbne døren hos nogen."""
    assert TJENESTER["allergiscan"]["environment"]["FLERE_FAMILIER"] == "${FLERE_FAMILIER:-0}"
