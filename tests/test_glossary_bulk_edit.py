import pytest

from tradutor_pgn.glossary_catalog import (
    GlossaryCatalog, GlossaryConflictError, GlossaryDuplicateError,
    GlossaryEntryDraft, GlossaryEntryChanges,
)


@pytest.fixture
def catalog(tmp_path):
    catalog = GlossaryCatalog(str(tmp_path / "catalog.db"))
    catalog.initialize()
    catalog.add(GlossaryEntryDraft("rook", "torre"), catalog.list_entries().catalog_revision)
    catalog.add(GlossaryEntryDraft("bishop", "bispo"), catalog.list_entries().catalog_revision)
    return catalog


def test_bulk_updates_selected_entries_once(catalog):
    before = catalog.list_entries()
    ids = [entry.stable_id for entry in before.entries]
    result = catalog.update_many(ids, before.catalog_revision,
                                 GlossaryEntryChanges(rule_type="cleanup", scope="en>pt", priority=3))
    assert [(e.rule_type, e.scope, e.priority, e.revision) for e in result.snapshot.entries] == [
        ("cleanup", "en>pt", 3, 2), ("cleanup", "en>pt", 3, 2)]
    assert result.snapshot.catalog_revision == before.catalog_revision + 1


def test_bulk_rejects_stale_snapshot(catalog):
    before = catalog.list_entries()
    catalog.add(GlossaryEntryDraft("king", "rei"), before.catalog_revision)
    with pytest.raises(GlossaryConflictError):
        catalog.update_many([before.entries[0].stable_id], before.catalog_revision,
                            GlossaryEntryChanges(priority=2))
    assert catalog.list_entries().entries[0].priority == 0


def test_bulk_invalid_entry_rolls_back_all(catalog):
    before = catalog.list_entries()
    with pytest.raises(ValueError):
        catalog.update_many([e.stable_id for e in before.entries], before.catalog_revision,
                            GlossaryEntryChanges(scope="idioma-invalido"))
    assert catalog.list_entries() == before


def test_bulk_duplicate_rolls_back_all(catalog):
    before = catalog.list_entries()
    catalog.add(GlossaryEntryDraft("rook", "torre", scope="en>pt"), before.catalog_revision)
    before = catalog.list_entries()
    with pytest.raises(GlossaryDuplicateError):
        catalog.update_many([e.stable_id for e in before.entries[:2]], before.catalog_revision,
                            GlossaryEntryChanges(scope="en>pt"))
    assert catalog.list_entries() == before


def test_bulk_missing_id_and_empty_selection_are_rejected(catalog):
    before = catalog.list_entries()
    for ids in ([], [before.entries[0].stable_id, "missing"]):
        with pytest.raises(ValueError):
            catalog.update_many(ids, before.catalog_revision, GlossaryEntryChanges(priority=1))
        assert catalog.list_entries() == before


def test_bulk_does_not_bypass_automatic_rule_impact_review(catalog):
    before = catalog.list_entries()
    with pytest.raises(ValueError, match="automática"):
        catalog.update_many([before.entries[0].stable_id], before.catalog_revision,
                            GlossaryEntryChanges(rule_type="automatic"))
    assert catalog.list_entries() == before
    catalog.update(before.entries[0].stable_id, before.entries[0].revision,
                   GlossaryEntryChanges(rule_type="automatic"))
    before = catalog.list_entries()
    with pytest.raises(ValueError, match="automática"):
        catalog.update_many([before.entries[0].stable_id], before.catalog_revision,
                            GlossaryEntryChanges(priority=1))
    assert catalog.list_entries() == before


def test_preview_counts_only_actual_changes_and_hidden_selection(catalog):
    from tradutor_pgn.glossary_editor import summarize_bulk_change
    snapshot = catalog.list_entries()
    first, second = snapshot.entries
    summary = summarize_bulk_change(snapshot, {first.stable_id, second.stable_id},
                                    {first.stable_id}, "priority", 0)
    assert summary == {"selected": 2, "hidden": 1, "changed": 0}
    summary = summarize_bulk_change(snapshot, {first.stable_id, second.stable_id},
                                    {first.stable_id}, "priority", 3)
    assert summary == {"selected": 2, "hidden": 1, "changed": 2}


def test_bulk_delete_removes_only_selected_and_compacts_order(catalog):
    before = catalog.list_entries()
    catalog.add(GlossaryEntryDraft("king", "rei"), before.catalog_revision)
    before = catalog.list_entries()
    rook, bishop, king = before.entries
    result = catalog.delete_many([rook.stable_id, king.stable_id], before.catalog_revision)
    assert [e.stable_id for e in result.snapshot.entries] == [bishop.stable_id]
    assert result.snapshot.entries[0].position == 0
    assert result.snapshot.catalog_revision == before.catalog_revision + 1
    assert catalog.list_entries() == result.snapshot


def test_bulk_delete_rejects_stale_snapshot_and_changes_nothing(catalog):
    before = catalog.list_entries()
    catalog.add(GlossaryEntryDraft("king", "rei"), before.catalog_revision)
    current = catalog.list_entries()
    with pytest.raises(GlossaryConflictError):
        catalog.delete_many([before.entries[0].stable_id], before.catalog_revision)
    assert catalog.list_entries() == current


def test_bulk_delete_rejects_missing_repeated_or_empty_ids_atomically(catalog):
    before = catalog.list_entries()
    first = before.entries[0].stable_id
    for ids in ([], [first, first], [first, "missing"]):
        with pytest.raises(ValueError):
            catalog.delete_many(ids, before.catalog_revision)
        assert catalog.list_entries() == before
