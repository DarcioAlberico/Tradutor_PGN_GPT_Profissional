from pathlib import Path
import json
import sqlite3

import pytest

from tradutor_pgn.glossary_catalog import GlossaryCatalog, GlossaryEntryDraft
from tradutor_pgn.glossary_backup_inspection import format_backup_inspection, read_backup_manifest
from tradutor_pgn.glossary_types import GLOSSARY_RULE_TYPES


def valid_manifest(**changes):
    counts = {name: 0 for name in GLOSSARY_RULE_TYPES}
    counts[GLOSSARY_RULE_TYPES[0]] = 2
    data = {"version": 1, "fingerprint_algorithm": "glossary-logical-sha256-v1",
            "fingerprint": "0123456789abcdef" * 4, "catalog_revision": 3,
            "default_scope": "en>pt", "entry_count": 2, "phase_counts": counts}
    data.update(changes)
    return data


def write_manifest(tmp_path, data):
    path = tmp_path / "manifesto.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_manifest_reader_accepts_a_consistent_manifest(tmp_path):
    data = valid_manifest()
    assert read_backup_manifest(write_manifest(tmp_path, data)) == data
    zero = valid_manifest(entry_count=0, default_scope="",
                          phase_counts={name: 0 for name in GLOSSARY_RULE_TYPES})
    assert read_backup_manifest(write_manifest(tmp_path, zero)) == zero


@pytest.mark.parametrize("data", [
    [], {"version": 1}, dict(valid_manifest(), extra=1),
])
def test_manifest_reader_rejects_wrong_shape(tmp_path, data):
    with pytest.raises(ValueError, match="Formato"):
        read_backup_manifest(write_manifest(tmp_path, data))


def _counts(**changes):
    counts = {name: 0 for name in GLOSSARY_RULE_TYPES}
    counts[GLOSSARY_RULE_TYPES[0]] = 2
    counts.update(changes)
    return counts


@pytest.mark.parametrize("changes", [
    {"version": 2}, {"version": True}, {"version": "1"}, {"version": 1.0},
    {"fingerprint_algorithm": "sha256"},
    {"fingerprint": 7}, {"fingerprint": "A" * 64}, {"fingerprint": "a" * 63},
    {"catalog_revision": 0}, {"catalog_revision": True}, {"catalog_revision": "3"},
    {"default_scope": None},
    {"entry_count": -1}, {"entry_count": "2"}, {"entry_count": 3},
    {"phase_counts": [2]}, {"phase_counts": {GLOSSARY_RULE_TYPES[0]: 2}},
    {"phase_counts": _counts(extra=0)},
    {"phase_counts": _counts(**{GLOSSARY_RULE_TYPES[1]: -1}, **{GLOSSARY_RULE_TYPES[0]: 3})},
    {"phase_counts": _counts(**{GLOSSARY_RULE_TYPES[0]: True, GLOSSARY_RULE_TYPES[1]: 1})},
    {"phase_counts": _counts(**{GLOSSARY_RULE_TYPES[0]: "2"})},
])
def test_manifest_reader_rejects_inconsistent_content(tmp_path, changes):
    with pytest.raises(ValueError, match="Conteúdo"):
        read_backup_manifest(write_manifest(tmp_path, valid_manifest(**changes)))


def test_inspection_is_read_only_and_reports_hash_and_counts(tmp_path):
    catalog = GlossaryCatalog(str(tmp_path / "catalog.db"))
    catalog.initialize()
    catalog.add(GlossaryEntryDraft("secret original", "secret result"), 1)
    backup_path = tmp_path / "backup.db"
    catalog.backup(str(backup_path))
    before = backup_path.read_bytes()
    live = catalog.list_entries()
    inspection = catalog.inspect_backup(str(backup_path))
    report = format_backup_inspection(inspection)
    assert inspection.snapshot.catalog_revision == live.catalog_revision
    assert len(inspection.snapshot.entries) == 1 and len(inspection.fingerprint) == 64
    assert "1 entrada" in report and inspection.fingerprint in report
    assert "secret" not in report and str(tmp_path) not in report
    assert backup_path.read_bytes() == before and catalog.list_entries() == live


def test_invalid_backup_is_rejected_without_modifying_it(tmp_path):
    catalog = GlossaryCatalog(str(tmp_path / "catalog.db"))
    catalog.initialize()
    backup = tmp_path / "invalid.db"
    backup.write_bytes(b"not sqlite")
    with pytest.raises(sqlite3.DatabaseError):
        catalog.inspect_backup(str(backup))
    assert backup.read_bytes() == b"not sqlite"


def test_inspection_fingerprint_changes_when_backup_content_changes(tmp_path):
    catalog = GlossaryCatalog(str(tmp_path / "catalog.db"))
    catalog.initialize()
    backup = Path(tmp_path / "snapshot.db")
    catalog.backup(str(backup))
    first = catalog.inspect_backup(str(backup))
    catalog.add(GlossaryEntryDraft("rook", "torre"), 1)
    catalog.backup(str(backup))
    second = catalog.inspect_backup(str(backup))
    assert first.fingerprint != second.fingerprint
    assert len(second.snapshot.entries) == 1
