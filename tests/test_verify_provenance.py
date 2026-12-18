import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from tradutor_pgn import delivery_hashes


def test_provenance_checks_manifest_and_sbom_hashes(tmp_path):
    manifest = tmp_path / "somas.txt"
    sbom = tmp_path / "sbom.json"
    sbom.write_bytes(b"inventario")
    delivery_hashes.write_checksums([sbom], manifest)
    provenance = tmp_path / "proveniencia.json"
    info = {
        "schema_version": 1, "version": "0.4.0", "commit": None, "dirty": None,
        "lock_sha256": "a" * 64,
        "checksums_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
        "sbom_sha256": hashlib.sha256(sbom.read_bytes()).hexdigest(),
    }
    provenance.write_text(json.dumps(info), encoding="utf-8")
    assert delivery_hashes.verify_provenance(provenance, manifest, sbom) == []
    manifest.write_text("0" * 64 + "  sbom.json\n", encoding="utf-8")
    sbom.write_bytes(b"alterado")
    assert {"manifesto", "inventário"}.issubset(delivery_hashes.verify_provenance(provenance, manifest, sbom))


def test_provenance_refuses_a_different_sbom_than_manifest(tmp_path):
    listed = tmp_path / "listed.json"
    other = tmp_path / "other.json"
    listed.write_bytes(b"listed")
    other.write_bytes(b"other")
    manifest = tmp_path / "hashes.txt"
    delivery_hashes.write_checksums([listed], manifest)
    provenance = tmp_path / "proveniencia.json"
    provenance.write_text(json.dumps({
        "schema_version": 1, "version": "0.4.0", "commit": None, "dirty": None,
        "lock_sha256": "a" * 64,
        "checksums_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
        "sbom_sha256": hashlib.sha256(other.read_bytes()).hexdigest(),
    }), encoding="utf-8")
    assert "inventário no manifesto" in delivery_hashes.verify_provenance(provenance, manifest, other)


@pytest.mark.parametrize("data", [[], {}, {"schema_version": True}, {"schema_version": 1, "checksums_sha256": "x"}])
def test_provenance_rejects_invalid_structure(tmp_path, data):
    path = tmp_path / "proveniencia.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        delivery_hashes.verify_provenance(path, tmp_path / "manifesto", tmp_path / "sbom")


def test_cli_checks_provenance_when_requested(tmp_path):
    package = tmp_path / "setup.exe"
    package.write_bytes(b"data")
    manifest = tmp_path / "somas.txt"
    sbom = tmp_path / "sbom.json"
    sbom.write_bytes(b"sbom")
    delivery_hashes.write_checksums([package, sbom], manifest)
    provenance = tmp_path / "proveniencia.json"
    provenance.write_text(json.dumps({
        "schema_version": 1, "version": "0.4.0", "commit": None, "dirty": None,
        "lock_sha256": "a" * 64,
        "checksums_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
        "sbom_sha256": hashlib.sha256(sbom.read_bytes()).hexdigest(),
    }), encoding="utf-8")
    script = Path(__file__).resolve().parents[1] / "instalador" / "verificar-entregas.py"
    command = [sys.executable, str(script), str(manifest), "--proveniencia", str(provenance), "--sbom", str(sbom)]
    assert subprocess.run(command, capture_output=True).returncode == 0
    info = json.loads(provenance.read_text(encoding="utf-8"))
    info["sbom_sha256"] = "0" * 64
    provenance.write_text(json.dumps(info), encoding="utf-8")
    assert subprocess.run(command, capture_output=True).returncode != 0


def test_cli_handles_deeply_nested_provenance_without_traceback(tmp_path):
    package = tmp_path / "setup.exe"
    package.write_bytes(b"data")
    manifest = tmp_path / "somas.txt"
    delivery_hashes.write_checksums([package], manifest)
    sbom = tmp_path / "sbom.json"
    sbom.write_bytes(b"sbom")
    provenance = tmp_path / "proveniencia.json"
    provenance.write_text("[" * 10000 + "]" * 10000, encoding="utf-8")
    script = Path(__file__).resolve().parents[1] / "instalador" / "verificar-entregas.py"
    result = subprocess.run([sys.executable, str(script), str(manifest), "--proveniencia", str(provenance),
                             "--sbom", str(sbom)], capture_output=True)
    assert result.returncode != 0
    assert b"Traceback" not in result.stderr


def _valid_provenance_info():
    return {
        "schema_version": 1, "version": "0.4.0", "commit": "b" * 40, "dirty": False,
        "lock_sha256": "a" * 64, "checksums_sha256": "c" * 64, "sbom_sha256": "d" * 64,
    }


@pytest.mark.parametrize("change", [
    {"schema_version": 2}, {"schema_version": 1.0}, {"version": 4}, {"dirty": "sim"}, {"dirty": 0},
    {"commit": "B" * 40}, {"commit": "b" * 41}, {"commit": 7}, {"lock_sha256": "a" * 63},
    {"checksums_sha256": None}, {"sbom_sha256": "g" * 64},
])
def test_provenance_rejects_each_malformed_field(tmp_path, change):
    path = tmp_path / "proveniencia.json"
    path.write_text(json.dumps({**_valid_provenance_info(), **change}), encoding="utf-8")
    with pytest.raises(ValueError, match="inválido"):
        delivery_hashes.verify_provenance(path, tmp_path / "manifesto", tmp_path / "sbom")


@pytest.mark.parametrize("change", [{}, {"commit": "e" * 64}, {"commit": None, "dirty": None}, {"dirty": True}])
def test_provenance_accepts_well_formed_records_and_reports_missing_files(tmp_path, change):
    path = tmp_path / "proveniencia.json"
    path.write_text(json.dumps({**_valid_provenance_info(), **change}), encoding="utf-8")
    assert delivery_hashes.verify_provenance(path, tmp_path / "manifesto", tmp_path / "sbom") == [
        "inventário no manifesto", "manifesto", "inventário"]


def test_provenance_refuses_oversized_record(tmp_path):
    path = tmp_path / "proveniencia.json"
    path.write_bytes(b" " * 65537)
    with pytest.raises(ValueError, match="excede o limite"):
        delivery_hashes.verify_provenance(path, tmp_path / "manifesto", tmp_path / "sbom")


def test_provenance_requires_sbom_beside_the_manifest(tmp_path):
    sbom = tmp_path / "sbom.json"
    sbom.write_bytes(b"inventario")
    manifest = tmp_path / "sub" / "somas.txt"
    manifest.parent.mkdir()
    digest = hashlib.sha256(sbom.read_bytes()).hexdigest()
    manifest.write_text(f"{digest}  sbom.json\n", encoding="utf-8")
    path = tmp_path / "proveniencia.json"
    path.write_text(json.dumps({**_valid_provenance_info(), "sbom_sha256": digest,
                                "checksums_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest()}),
                    encoding="utf-8")
    assert delivery_hashes.verify_provenance(path, manifest, sbom) == ["inventário no manifesto"]
