import json

import pytest

from tradutor_pgn.glossary_catalog import CatalogSnapshot, GlossaryEntry, ImportPreview, ImportReference, ImportResult, ImportRow
from tradutor_pgn.glossary_import_report import import_preview_report, import_result_report, write_import_report


def test_report_is_deterministic_and_covers_all_rows():
    incoming = GlossaryEntry("temporary", "rook", "castelo")
    existing = GlossaryEntry("stable", "rook", "torre")
    preview = ImportPreview((ImportRow(1, "conflict", ("rook", "castelo"), incoming,
                             references=(ImportReference(existing, "catalog"),)),
                             ImportRow(2, "invalid", ("bad",), message="tipo inválido")), 4)
    report = import_preview_report(preview)
    data = json.loads(report)
    assert report == import_preview_report(preview)
    assert data["tipo"] == "previa" and data["revisao_catalogo"] == 4
    assert data["contagens"] == {"new": 0, "duplicate": 0, "conflict": 1, "invalid": 1}
    assert data["linhas"][0]["referencias"][0]["entrada"]["substituicao"] == "torre"
    assert data["linhas"][1]["origem"] == ["bad"]
    assert len(data["id_previa_sha256"]) == 64
    assert data["id_previa_sha256"] != json.loads(import_preview_report(ImportPreview(preview.rows, 5)))["id_previa_sha256"]


def test_report_ignores_random_ids_of_uncommitted_entries():
    first = ImportRow(1, "new", ("a", "b"), GlossaryEntry("random1", "a", "b"))
    second = ImportRow(1, "new", ("a", "b"), GlossaryEntry("random2", "a", "b"))
    assert import_preview_report(ImportPreview((first,), 1)) == import_preview_report(ImportPreview((second,), 1))


def test_report_hash_changes_for_content_and_reports_reference_omissions():
    first = ImportRow(1, "new", ("a", "b"), GlossaryEntry("x", "a", "b"))
    second = ImportRow(1, "new", ("a", "c"), GlossaryEntry("x", "a", "c"), references_omitted=2)
    one = json.loads(import_preview_report(ImportPreview((first,), 1)))
    two = json.loads(import_preview_report(ImportPreview((second,), 1)))
    assert one["id_previa_sha256"] != two["id_previa_sha256"]
    assert two["linhas"][0]["referencias_omitidas"] == 2


def test_result_report_identifies_committed_operation_and_includes_preview():
    preview = ImportPreview((ImportRow(1, "new", ("a", "b"), GlossaryEntry("x", "a", "b")),), 2)
    result = ImportResult(CatalogSnapshot((), 3), preview, 1, True, "espelho pendente")
    report = json.loads(import_result_report(result, "operation-123"))
    assert report["tipo"] == "importacao_concluida"
    assert report["id_operacao"] == "operation-123"
    assert report["revisao_resultante"] == 3 and report["inseridas"] == 1
    assert report["espelho_pendente"] and report["aviso"] == "espelho pendente"
    assert report["previa"]["tipo"] == "previa"


def test_report_export_is_exact_and_never_overwrites(tmp_path):
    preview = ImportPreview((ImportRow(1, "new", ("á", "b"), GlossaryEntry("x", "á", "b")),), 2)
    report = import_preview_report(preview)
    path = tmp_path / "report.json"
    write_import_report(path, report)
    assert path.read_bytes() == report.encode("utf-8")
    with pytest.raises(FileExistsError):
        write_import_report(path, "outro")
    assert path.read_bytes() == report.encode("utf-8")
