import hashlib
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
