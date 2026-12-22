import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

from tradutor_pgn import delivery_hashes


def test_verifier_detects_modified_and_missing_files(tmp_path):
    first = tmp_path / "setup.exe"
    second = tmp_path / "portable.zip"
    first.write_bytes(b"setup")
    second.write_bytes(b"zip")
    manifest = tmp_path / "SHA256SUMS.txt"
    delivery_hashes.write_checksums([first, second], manifest)
    assert delivery_hashes.verify_checksums(manifest) == []
    first.write_bytes(b"changed")
    second.unlink()
    assert delivery_hashes.verify_checksums(manifest) == ["setup.exe", "portable.zip"]


@pytest.mark.parametrize("name", ["../outside.exe", "C:\\outside.exe", "folder/file.exe", ".", ".."])
def test_verifier_rejects_paths_outside_manifest_directory(tmp_path, name):
    manifest = tmp_path / "SHA256SUMS.txt"
    manifest.write_text(f"{'0' * 64}  {name}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        delivery_hashes.verify_checksums(manifest)


def test_verifier_rejects_empty_or_duplicate_manifest(tmp_path):
    manifest = tmp_path / "SHA256SUMS.txt"
    manifest.write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        delivery_hashes.verify_checksums(manifest)
    digest = hashlib.sha256(b"setup").hexdigest()
    manifest.write_text(f"{digest}  setup.exe\n{digest}  SETUP.EXE\n", encoding="utf-8")
    with pytest.raises(ValueError):
        delivery_hashes.verify_checksums(manifest)


def test_verification_command_reports_integrity_and_returns_error_on_change(tmp_path):
    delivery = tmp_path / "setup.exe"
    delivery.write_bytes(b"one")
    manifest = tmp_path / "SHA256SUMS.txt"
    delivery_hashes.write_checksums([delivery], manifest)
    script = Path(__file__).resolve().parents[1] / "instalador" / "verificar-entregas.py"
    command = [sys.executable, str(script), str(manifest)]
    assert subprocess.run(command, capture_output=True).returncode == 0
    delivery.write_bytes(b"different")
    result = subprocess.run(command, capture_output=True)
    assert result.returncode != 0
    assert b"setup.exe" in result.stdout


@pytest.fixture
def conferir(monkeypatch, capsys):
    """O comando no proprio processo: devolve o codigo de saida e o que ele disse."""
    script = Path(__file__).resolve().parents[1] / "instalador" / "verificar-entregas.py"
    spec = importlib.util.spec_from_file_location("verificar_entregas_sob_teste", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def rodar(*argumentos):
        monkeypatch.setattr(sys, "argv", ["verificar-entregas.py", *map(str, argumentos)])
        codigo = module.main()
        return codigo, capsys.readouterr().out
    return rodar


@pytest.fixture
def entrega(tmp_path):
    for nome in ("setup.exe", "portable.zip", "sbom.json"):
        (tmp_path / nome).write_bytes(nome.encode())
    manifesto = tmp_path / "SHA256SUMS.txt"
    delivery_hashes.write_checksums([tmp_path / n for n in ("setup.exe", "portable.zip", "sbom.json")], manifesto)
    (tmp_path / "proveniencia.json").write_text(json.dumps({
        "schema_version": 1, "version": "0.4.0", "commit": None, "dirty": None, "lock_sha256": "a" * 64,
        "checksums_sha256": hashlib.sha256(manifesto.read_bytes()).hexdigest(),
        "sbom_sha256": hashlib.sha256(b"sbom.json").hexdigest(),
    }), encoding="utf-8")
    return tmp_path


def test_command_names_every_file_that_diverged(conferir, entrega):
    manifesto = entrega / "SHA256SUMS.txt"
    assert conferir(manifesto) == (0, "Hashes conferem. Isso não comprova a origem do manifesto.\n")
    (entrega / "setup.exe").write_bytes(b"changed")
    (entrega / "portable.zip").unlink()
    assert conferir(manifesto) == (
        1, "Divergente ou indisponível: setup.exe\nDivergente ou indisponível: portable.zip\n")


def test_command_adds_the_provenance_failures(conferir, entrega):
    argumentos = (entrega / "SHA256SUMS.txt", "--proveniencia", entrega / "proveniencia.json",
                  "--sbom", entrega / "sbom.json")
    assert conferir(*argumentos)[0] == 0
    (entrega / "sbom.json").write_bytes(b"changed")
    assert conferir(*argumentos) == (
        1, "Divergente ou indisponível: sbom.json\nDivergente ou indisponível: inventário\n")


def test_command_tells_unverifiable_from_divergent(conferir, tmp_path):
    codigo, texto = conferir(tmp_path / "nao-existe.txt")
    assert codigo == 2
    assert texto.startswith("Não foi possível verificar: ")


@pytest.mark.parametrize("opcao", ["--proveniencia", "--sbom"])
def test_command_refuses_half_of_the_provenance_pair(conferir, entrega, capsys, opcao):
    with pytest.raises(SystemExit) as parada:
        conferir(entrega / "SHA256SUMS.txt", opcao, entrega / "sbom.json")
    assert parada.value.code == 2
    assert "devem ser informados juntos" in capsys.readouterr().err
