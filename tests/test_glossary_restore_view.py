import pytest

from tradutor_pgn.glossary_catalog import CatalogSnapshot, GlossaryEntry, RestorePreview
from tradutor_pgn.glossary_restore_view import restore_changes, filter_restore_changes, page_restore_changes, format_restore_entry


def test_restore_changes_keep_before_and_after_and_support_filters():
    a = GlossaryEntry("a", "rook", "torre")
    b = GlossaryEntry("b", "bishop", "bispo")
    c = GlossaryEntry("c", "knight", "cavalo")
    a2 = GlossaryEntry("a", "rook", "castelo")
    before = CatalogSnapshot((a, b), 2)
    after = CatalogSnapshot((a2, c), 1)
    preview = RestorePreview(before, after, (c,), (b,), ((a, a2),), "fingerprint")
    rows = restore_changes(preview)
    assert [row.kind for row in rows] == ["changed", "removed", "added"]
    assert filter_restore_changes(rows, kind="changed", query="castelo") == [rows[0]]
    assert filter_restore_changes(rows, kind="all", query="BISPO") == [rows[1]]
    assert page_restore_changes(rows * 30, 99, page_size=20)[1:] == (4, 5)
    # Um tamanho que NAO e o padrao (20): o que foi pedido e o que vale.
    last, index, pages = page_restore_changes(rows * 30, 99, page_size=25)
    assert (len(last), index, pages) == (15, 3, 4)
    assert "ausente" in format_restore_entry(None).lower()
    assert "torre" in format_restore_entry(a) and "castelo" in format_restore_entry(a2)


def test_restore_view_escapes_newlines_and_marks_truncated_text():
    entry = GlossaryEntry("id", "a" * 200, "primeira\nsegunda")
    text = format_restore_entry(entry)
    assert "[truncado]" in text
    assert "a" * 200 not in text
    assert "primeira\\nsegunda" in text
    assert "\n" not in text


def test_restore_filter_requires_every_term_on_either_side_and_rejects_unknown_kind():
    a = GlossaryEntry("a", "rook", "torre")
    b = GlossaryEntry("b", "bishop", "bispo")
    c = GlossaryEntry("c", "knight", "cavalo", priority=7)
    a2 = GlossaryEntry("a", "rook", "castelo")
    preview = RestorePreview(CatalogSnapshot((a, b), 2), CatalogSnapshot((a2, c), 1),
                             (c,), (b,), ((a, a2),), "fingerprint")
    rows = restore_changes(preview)
    assert filter_restore_changes(rows, query="torre castelo") == [rows[0]]
    assert filter_restore_changes(rows, query="knight bispo") == []
    assert filter_restore_changes(rows, query="adicionada 7") == [rows[2]]
    assert filter_restore_changes(rows, kind="removed", query="b") == [rows[1]]
    assert filter_restore_changes(rows) == rows
    with pytest.raises(ValueError):
        filter_restore_changes(rows, kind="todas")
