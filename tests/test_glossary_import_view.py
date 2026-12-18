import pytest

from tradutor_pgn.glossary_catalog import GlossaryEntry, ImportReference, ImportRow
from tradutor_pgn.glossary_import_view import (
    filter_import_rows, format_import_row, page_import_rows, format_import_comparison,
)


def make_rows():
    first = GlossaryEntry("a", "bishop", "bispo", scope="en>pt")
    second = GlossaryEntry("b", "rook", "castelo", scope="pt")
    ref = GlossaryEntry("c", "rook", "torre", scope="pt", priority=2)
    return [ImportRow(1, "new", (), first),
            ImportRow(2, "conflict", (), second, references=(ImportReference(ref, "catalog"),)),
            ImportRow(3, "invalid", ("entrada estranha",), message="tipo inválido")]


def test_import_filter_finds_status_and_catalog_reference_without_changing_rows():
    rows = make_rows()
    assert filter_import_rows(rows, status="conflict", query="TORRE") == [rows[1]]
    assert filter_import_rows(rows, status="all", query="invalido") == [rows[2]]
    assert filter_import_rows(rows, status="new", query="rook") == []
    assert len(rows) == 3


def test_import_page_clamps_and_keeps_all_rows_accessible():
    rows = make_rows() * 50
    first, index, pages = page_import_rows(rows, 0, page_size=40)
    last, final, pages_again = page_import_rows(rows, 999, page_size=40)
    assert len(first) == 40
    assert pages == pages_again == 4
    assert final == 3 and len(last) == 30
    assert page_import_rows([], 2, page_size=40) == ([], 0, 0)


def test_import_comparison_labels_source_priority_and_limits_references():
    row = make_rows()[1]
    text = format_import_row(row)
    assert "Importação" in text and "castelo" in text
    assert "Catálogo" in text and "torre" in text and "prioridade=2" in text
    assert "conflitante" in text


def test_long_fields_are_visibly_truncated_and_omissions_are_counted():
    entry = GlossaryEntry("a", "a" * 800, "resultado")
    row = ImportRow(1, "conflict", (), entry, references_omitted=3)
    text = format_import_row(row)
    assert "[texto truncado]" in text
    assert "3 referência(s) não exibidas" in text
    assert "a" * 800 not in text


def test_comparison_separates_import_and_existing_references():
    imported, existing = format_import_comparison(make_rows()[1])
    assert "castelo" in imported and "torre" not in imported
    assert "Catálogo" in existing and "torre" in existing and "castelo" not in existing


def test_comparison_explains_absent_references_and_invalid_rows():
    imported, existing = format_import_comparison(make_rows()[0])
    assert "bishop" in imported and "Nenhuma referência" in existing
    imported, existing = format_import_comparison(make_rows()[2])
    assert "entrada estranha" in imported and "tipo inválido" in imported
    assert "Nenhuma referência" in existing


def test_comparison_shows_prior_row_and_omissions():
    ref = GlossaryEntry("x", "rook", "torre")
    row = ImportRow(4, "duplicate", (), ref, references=(ImportReference(ref, "preview", 2),),
                    references_omitted=3)
    imported, existing = format_import_comparison(row)
    assert "duplicada" in imported
    assert "Entrada anterior 2" in existing and "3 referência(s) não exibidas" in existing


def test_import_filter_requires_every_term_and_rejects_unknown_status():
    rows = make_rows()
    assert filter_import_rows(rows, query="rook torre") == [rows[1]]
    assert filter_import_rows(rows, query="rook bispo") == []
    assert filter_import_rows(rows, query="estranha") == [rows[2]]
    assert filter_import_rows(rows, query="en>pt") == [rows[0]]
    assert filter_import_rows(rows) == rows
    with pytest.raises(ValueError):
        filter_import_rows(rows, status="todas")
