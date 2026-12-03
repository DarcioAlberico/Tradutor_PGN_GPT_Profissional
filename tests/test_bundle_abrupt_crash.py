"""Interrupção abrupta durante a publicação de um pacote."""
import subprocess
import sys

import pytest

from tradutor_pgn.translation_library import inspect_staging_directories, list_bundles


def test_crash_after_generation_preserves_source_and_hides_partial_package(tmp_path):
    source = tmp_path / "livro.pgn"
    source.write_bytes(b"original preservado")
    root = tmp_path / "biblioteca"
    code = r'''
import os, sys
from pathlib import Path
import tradutor_pgn.translation_output as output

def generate(path):
    Path(path).write_bytes(b"traducao gerada")
    return True

def crash(*args, **kwargs):
    os._exit(73)

output._copy_source_snapshot = crash
output.publish_translation_bundle(sys.argv[1], "pt", sys.argv[2], generate)
'''
    result = subprocess.run([sys.executable, "-c", code, str(source), str(root)], timeout=20)
    assert result.returncode == 73
    assert source.read_bytes() == b"original preservado"
    assert list_bundles(root) == []
    staging = inspect_staging_directories(root, min_age_seconds=0)
    assert staging.total == 1
    files = list((root / staging.entries[0].name).iterdir())
    assert len(files) == 1
    assert files[0].read_bytes() == b"traducao gerada"


@pytest.mark.parametrize(("phase", "expected_names"), [
    ("hash", {"livro.pgn", "livro-BR.pgn"}),
    ("lock", {"livro.pgn", "livro-BR.pgn", "manifesto.json"}),
])
def test_crash_after_copy_or_manifest_does_not_publish_partial_package(tmp_path, phase, expected_names):
    source = tmp_path / "livro.pgn"
    source.write_bytes(b"original preservado")
    root = tmp_path / "biblioteca"
    code = r'''
import os, sys
from pathlib import Path
import tradutor_pgn.translation_output as output

def generate(path):
    Path(path).write_bytes(b"traducao gerada")
    return True

def crash(*args, **kwargs):
    os._exit(73)

if sys.argv[3] == "hash":
    output.source_sha256 = crash
else:
    output._publication_thread_lock = crash
output.publish_translation_bundle(sys.argv[1], "pt", sys.argv[2], generate)
'''
    result = subprocess.run([sys.executable, "-c", code, str(source), str(root), phase], timeout=20)
    assert result.returncode == 73
    assert source.read_bytes() == b"original preservado"
    assert list_bundles(root) == []
    staging = inspect_staging_directories(root, min_age_seconds=0)
    assert staging.total == 1
    directory = root / staging.entries[0].name
    assert {file.name for file in directory.iterdir()} == expected_names
    assert (directory / "livro.pgn").read_bytes() == b"original preservado"
    assert (directory / "livro-BR.pgn").read_bytes() == b"traducao gerada"
