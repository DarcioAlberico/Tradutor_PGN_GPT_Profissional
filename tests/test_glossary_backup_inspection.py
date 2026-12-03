from pathlib import Path
import sqlite3

import pytest

from tradutor_pgn.glossary_catalog import GlossaryCatalog, GlossaryEntryDraft
from tradutor_pgn.glossary_backup_inspection import format_backup_inspection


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
