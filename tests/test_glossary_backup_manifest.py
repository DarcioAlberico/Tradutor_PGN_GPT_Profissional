import json

import pytest

from tradutor_pgn.glossary_backup_inspection import (
    backup_manifest, compare_backup_manifest, read_backup_manifest, write_backup_manifest,
)
from tradutor_pgn.glossary_catalog import GlossaryCatalog, GlossaryEntryDraft


def inspection(tmp_path):
    catalog = GlossaryCatalog(str(tmp_path / "catalog.db"))
    catalog.initialize()
    catalog.add(GlossaryEntryDraft("segredo", "tradução"), 1)
    path = tmp_path / "backup.db"
    catalog.backup(str(path))
    return catalog.inspect_backup(str(path))


def test_manifest_round_trip_is_aggregated_and_refuses_overwrite(tmp_path):
    snapshot = inspection(tmp_path)
    path = tmp_path / "manifesto.json"
    write_backup_manifest(path, snapshot)
    raw = path.read_text(encoding="utf-8")
    assert "segredo" not in raw and "tradução" not in raw and str(tmp_path) not in raw
    manifest = read_backup_manifest(path)
    assert manifest == backup_manifest(snapshot)
    assert compare_backup_manifest(snapshot, manifest) == ()
    with pytest.raises(FileExistsError):
        write_backup_manifest(path, snapshot)
    assert path.read_text(encoding="utf-8") == raw


def test_comparison_detects_changed_data_and_malformed_manifest(tmp_path):
    snapshot = inspection(tmp_path)
    manifest = backup_manifest(snapshot)
    changed = dict(manifest, fingerprint="0" * 64)
    assert "impressão digital" in compare_backup_manifest(snapshot, changed)
    path = tmp_path / "manifesto.json"
    path.write_text(json.dumps(dict(manifest, entry_count=True)), encoding="utf-8")
    with pytest.raises(ValueError):
        read_backup_manifest(path)
    path.write_text('{"version":1,"version":1}', encoding="utf-8")
    with pytest.raises(ValueError):
        read_backup_manifest(path)
    path.write_bytes(b" " * 65537)
    with pytest.raises(ValueError):
        read_backup_manifest(path)


def test_new_backup_is_detected_by_existing_manifest(tmp_path):
    first = inspection(tmp_path)
    path = tmp_path / "manifesto.json"
    write_backup_manifest(path, first)
    catalog = GlossaryCatalog(str(tmp_path / "catalog.db"))
    catalog.add(GlossaryEntryDraft("outro", "outro resultado"), first.snapshot.catalog_revision)
    backup = tmp_path / "backup2.db"
    catalog.backup(str(backup))
    differences = compare_backup_manifest(catalog.inspect_backup(str(backup)), read_backup_manifest(path))
    assert "impressão digital" in differences and "total de entradas" in differences
