"""Falhas de publicação e corrupção parcial de pacotes isolados."""
import errno
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tradutor_pgn.translation_library import list_bundles, verify_bundle
from tradutor_pgn.translation_output import publish_translation_bundle


def _publish(tmp_path):
    source = tmp_path / "livro.pgn"
    source.write_bytes(b"original protegido")
    root = tmp_path / "biblioteca"
    def generate(path):
        Path(path).write_bytes(b"traducao")
        return True
    result = publish_translation_bundle(str(source), "pt", str(root), generate)
    assert result.status == "published"
    return source, root, Path(result.bundle_dir)


def test_truncated_manifests_are_never_reported_as_verified_and_files_are_preserved(tmp_path):
    source, root, bundle = _publish(tmp_path)
    manifest = bundle / "manifesto.json"
    full = manifest.read_bytes()
    original_files = {p.name: p.read_bytes() for p in bundle.glob("*.pgn")}
    for end in (0, 1, len(full) // 4, len(full) // 2, len(full.rstrip()) - 1):
        manifest.write_bytes(full[:end])
        assert list_bundles(root)[0].status == "invalid"
        assert verify_bundle(bundle).status == "unavailable"
        assert {p.name: p.read_bytes() for p in bundle.glob("*.pgn")} == original_files
    assert source.read_bytes() == b"original protegido"


def test_structurally_incomplete_manifest_is_not_treated_as_legacy(tmp_path):
    _source, root, bundle = _publish(tmp_path)
    manifest = bundle / "manifesto.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    del data["files"]["original"]["sha256"]
    manifest.write_text(json.dumps(data), encoding="utf-8")
    assert list_bundles(root)[0].status == "invalid"
    assert verify_bundle(bundle).status == "unavailable"


@pytest.mark.parametrize("error", [PermissionError(errno.EACCES, "permissão"), OSError(errno.ENOSPC, "disco cheio")])
def test_copy_failure_does_not_replace_previously_published_bundle(tmp_path, error):
    source, root, existing = _publish(tmp_path)
    before = {p.name: p.read_bytes() for p in existing.iterdir()}
    def generate(path):
        Path(path).write_bytes(b"nova traducao")
        return True
    with patch("tradutor_pgn.translation_output._copy_source_snapshot", side_effect=error):
        result = publish_translation_bundle(str(source), "pt", str(root), generate)
    assert result.status == "failed"
    assert result.error is error
    assert {p.name: p.read_bytes() for p in existing.iterdir()} == before
    assert source.read_bytes() == b"original protegido"
    assert [item.directory for item in list_bundles(root)] == [existing]
    assert not list(root.glob(".*.tmp-*"))
