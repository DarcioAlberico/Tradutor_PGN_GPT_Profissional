
import pytest

from tradutor_pgn.database import initialize_database, record_occurrences, resolve_comment_ids, save_translation
from tradutor_pgn.translation_library_links import resolve_bundle_review


def seed(conn, path, source="en", target="pt"):
    save_translation(conn.cursor(), "hello", "olá", target, source)
    ids = resolve_comment_ids(conn.cursor(), target, ["hello"], source)
    record_occurrences(conn.cursor(), str(path), [(1, 1, 1, "hello")], ids)
    conn.commit()


def test_old_package_finds_unique_compatible_original_without_writing(tmp_path):
    source = tmp_path / "obras" / "livro.pgn"
    source.parent.mkdir()
    source.write_text("[Event Original]", encoding="utf8")
    bundle = tmp_path / "biblioteca" / "livro-BR"
    bundle.mkdir(parents=True)
    (bundle / "livro.pgn").write_bytes(source.read_bytes())
    (bundle / "livro-BR.pgn").write_text("translated", encoding="utf8")
    database = tmp_path / "cache.db"
    conn = initialize_database(str(database))
    seed(conn, source)
    conn.close()
    before = {p.name: p.read_bytes() for p in bundle.iterdir()}
    result = resolve_bundle_review(database, bundle)
    assert result.status == "compatible"
    assert (result.link.source_file, result.link.source_language, result.link.target_language) == (str(source), "en", "pt")
    assert {p.name: p.read_bytes() for p in bundle.iterdir()} == before


def test_identical_files_in_different_paths_are_ambiguous(tmp_path):
    source = tmp_path / "a" / "livro.pgn"
    source.parent.mkdir()
    source.write_text("original", encoding="utf8")
    second = tmp_path / "b" / "livro.pgn"
    second.parent.mkdir()
    second.write_bytes(source.read_bytes())
    bundle = tmp_path / "livro-BR"
    bundle.mkdir()
    (bundle / "livro.pgn").write_bytes(source.read_bytes())
    (bundle / "livro-BR.pgn").write_text("traduzido", encoding="utf8")
    database = tmp_path / "cache.db"
    conn = initialize_database(str(database))
    seed(conn, source)
    seed(conn, second)
    conn.close()
    result = resolve_bundle_review(database, bundle)
    assert result.status == "ambiguous" and result.link is None


def test_old_package_without_matching_original_is_not_linked(tmp_path):
    bundle = tmp_path / "livro-BR"
    bundle.mkdir()
    (bundle / "livro.pgn").write_text("original", encoding="utf8")
    (bundle / "livro-BR.pgn").write_text("translated", encoding="utf8")
    database = tmp_path / "cache.db"
    conn = initialize_database(str(database))
    conn.close()
    assert resolve_bundle_review(database, bundle).status == "unlinked"


def test_missing_candidate_does_not_allow_uncertain_match(tmp_path):
    source = tmp_path / "a" / "livro.pgn"
    source.parent.mkdir()
    source.write_text("original", encoding="utf8")
    missing = tmp_path / "b" / "livro.pgn"
    missing.parent.mkdir()
    missing.write_text("original", encoding="utf8")
    bundle = tmp_path / "livro-BR"
    bundle.mkdir()
    (bundle / "livro.pgn").write_bytes(source.read_bytes())
    (bundle / "livro-BR.pgn").write_text("translated", encoding="utf8")
    database = tmp_path / "cache.db"
    conn = initialize_database(str(database))
    seed(conn, source)
    seed(conn, missing)
    conn.close()
    missing.unlink()
    assert resolve_bundle_review(database, bundle).status == "unavailable"


def test_different_original_content_is_not_a_match(tmp_path):
    source = tmp_path / "a" / "livro.pgn"
    source.parent.mkdir()
    source.write_text("versão diferente", encoding="utf8")
    bundle = tmp_path / "livro-BR"
    bundle.mkdir()
    (bundle / "livro.pgn").write_text("original", encoding="utf8")
    (bundle / "livro-BR.pgn").write_text("translated", encoding="utf8")
    database = tmp_path / "cache.db"
    conn = initialize_database(str(database))
    seed(conn, source)
    conn.close()
    assert resolve_bundle_review(database, bundle).status == "unlinked"


def _legacy_with_source(tmp_path, *, name="livro.pgn"):
    source = tmp_path / "obras" / name
    source.parent.mkdir(exist_ok=True)
    source.write_text("[Event Original]", encoding="utf8")
    bundle = tmp_path / "biblioteca" / "livro-BR"
    bundle.mkdir(parents=True)
    (bundle / "livro.pgn").write_bytes(source.read_bytes())
    (bundle / "livro-BR.pgn").write_text("translated", encoding="utf8")
    database = tmp_path / "cache.db"
    return source, bundle, database


def _same_content(source, folder):
    copy = source.parent.parent / folder / source.name
    copy.parent.mkdir()
    copy.write_bytes(source.read_bytes())
    return copy


def _unlinked_manifest_bundle(tmp_path):
    """Pacote com manifesto integro mas sem `bundle_id`, como os antigos."""
    import json
    from pathlib import Path
    from tradutor_pgn.translation_output import publish_translation_bundle
    source = tmp_path / "obras" / "livro.pgn"
    source.parent.mkdir()
    source.write_text("[Event Original]", encoding="utf8")
    def generate(path):
        Path(path).write_text("traduzido", encoding="utf8")
        return True
    result = publish_translation_bundle(str(source), "pt", str(tmp_path / "biblioteca"), generate, source_language="en")
    manifest_path = Path(result.bundle_dir) / "manifesto.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf8"))
    del manifest["bundle_id"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf8")
    return source, Path(result.bundle_dir), tmp_path / "cache.db"


def test_review_resolution_cancelled_or_without_folder_reads_nothing(tmp_path):
    from unittest.mock import patch
    from tradutor_pgn.translation_library_links import ReviewResolution
    source, bundle, database = _legacy_with_source(tmp_path)
    with patch("tradutor_pgn.translation_library._legacy_bundle") as legacy:
        assert resolve_bundle_review(database, bundle, should_cancel=lambda: True) == ReviewResolution("canceled")
        assert resolve_bundle_review(database, tmp_path / "ausente") == ReviewResolution("unavailable")
        assert resolve_bundle_review(database, source) == ReviewResolution("unavailable")
    legacy.assert_not_called()


def test_incomplete_folder_without_manifest_is_unlinked(tmp_path):
    from tradutor_pgn.translation_library_links import ReviewResolution
    source, bundle, database = _legacy_with_source(tmp_path)
    conn = initialize_database(str(database))
    seed(conn, source)
    conn.close()
    (bundle / "livro-BR.pgn").unlink()
    assert resolve_bundle_review(database, bundle) == ReviewResolution("unlinked")


def test_manifest_without_identifier_searches_a_compatible_original(tmp_path):
    from tradutor_pgn.translation_library_links import ReviewLink, ReviewResolution
    source, bundle, database = _unlinked_manifest_bundle(tmp_path)
    conn = initialize_database(str(database))
    seed(conn, source)
    seed(conn, _same_content(source, "copia-es"), target="es")
    conn.close()
    assert resolve_bundle_review(database, bundle) == ReviewResolution("compatible", ReviewLink(str(source), "en", "pt"))


def test_manifest_search_requires_the_bundle_languages(tmp_path):
    from tradutor_pgn.translation_library_links import ReviewResolution
    source, bundle, database = _unlinked_manifest_bundle(tmp_path)
    conn = initialize_database(str(database))
    seed(conn, source, target="es")
    seed(conn, _same_content(source, "copia-fr"), source="fr")
    conn.close()
    assert resolve_bundle_review(database, bundle) == ReviewResolution("unlinked")


@pytest.mark.parametrize("status, expected", [("canceled", "canceled"), ("mismatch", "integrity")])
def test_manifest_search_rechecks_integrity(tmp_path, status, expected):
    from unittest.mock import patch
    from tradutor_pgn import translation_library
    from tradutor_pgn.translation_library import IntegrityResult
    source, bundle, database = _unlinked_manifest_bundle(tmp_path)
    conn = initialize_database(str(database))
    seed(conn, source)
    conn.close()
    first = translation_library.verify_bundle(bundle)
    with patch.object(translation_library, "verify_bundle", side_effect=[first, IntegrityResult(status)]):
        assert resolve_bundle_review(database, bundle).status == expected


def test_manifest_search_refuses_original_changed_after_verification(tmp_path):
    from unittest.mock import patch
    from tradutor_pgn import translation_library
    source, bundle, database = _unlinked_manifest_bundle(tmp_path)
    conn = initialize_database(str(database))
    seed(conn, source)
    conn.close()
    real = translation_library.verify_bundle
    def verify_then_change(directory, *, should_cancel=None):
        result = real(directory, should_cancel=should_cancel)
        if verify_then_change.calls == 1:
            (bundle / "livro.pgn").write_text("[Event Alterado]", encoding="utf8")
        verify_then_change.calls += 1
        return result
    verify_then_change.calls = 0
    with patch.object(translation_library, "verify_bundle", side_effect=verify_then_change):
        assert resolve_bundle_review(database, bundle).status == "integrity"


def test_original_without_file_cannot_be_matched(tmp_path):
    from tradutor_pgn.translation_library import LibraryBundle
    from tradutor_pgn.translation_library_links import ReviewResolution, _find_compatible_review
    assert _find_compatible_review(tmp_path / "x.db", LibraryBundle(tmp_path, "incomplete")) == \
        ReviewResolution("unavailable")


def test_candidates_need_same_file_name_and_known_languages(tmp_path):
    from tradutor_pgn.translation_library_links import ReviewResolution
    source, bundle, database = _legacy_with_source(tmp_path)
    renamed = tmp_path / "obras" / "outro.pgn"
    renamed.write_bytes(source.read_bytes())
    conn = initialize_database(str(database))
    seed(conn, renamed)
    seed(conn, _same_content(source, "copia-xx"), target="xx")
    seed(conn, _same_content(source, "copia-zz"), source="zz")
    conn.close()
    assert resolve_bundle_review(database, bundle) == ReviewResolution("unlinked")


def test_too_many_candidates_are_ambiguous_without_hashing_them(tmp_path):
    from unittest.mock import patch
    from tradutor_pgn import translation_library
    source, bundle, database = _legacy_with_source(tmp_path)
    conn = initialize_database(str(database))
    for index in range(101):
        seed(conn, tmp_path / f"copia{index}" / "livro.pgn")
    conn.close()
    real = translation_library._hash_file
    hashed = []
    def hash_and_record(path, should_cancel=None):
        hashed.append(path)
        return real(path, should_cancel)
    with patch.object(translation_library, "_hash_file", side_effect=hash_and_record):
        assert resolve_bundle_review(database, bundle).status == "ambiguous"
    assert hashed == [bundle / "livro.pgn"]


def test_exactly_one_hundred_candidates_are_still_compared(tmp_path):
    from tradutor_pgn.translation_library_links import ReviewLink, ReviewResolution
    source, bundle, database = _legacy_with_source(tmp_path)
    conn = initialize_database(str(database))
    seed(conn, source)
    for index in range(99):
        copy = tmp_path / f"copia{index}" / "livro.pgn"
        copy.parent.mkdir()
        copy.write_text(f"outro conteudo {index}", encoding="utf8")
        seed(conn, copy)
    conn.close()
    assert resolve_bundle_review(database, bundle) == ReviewResolution("compatible", ReviewLink(str(source), "en", "pt"))


@pytest.mark.parametrize("changed", ["original_durante_hash", "candidato_durante_hash", "original_depois"])
def test_files_changed_while_comparing_make_the_match_unavailable(tmp_path, changed):
    from pathlib import Path
    from unittest.mock import patch
    from tradutor_pgn import translation_library
    source, bundle, database = _legacy_with_source(tmp_path)
    conn = initialize_database(str(database))
    seed(conn, source)
    conn.close()
    original = bundle / "livro.pgn"
    real = translation_library._hash_file
    def hash_then_change(path, should_cancel=None):
        digest = real(path, should_cancel)
        if changed == "original_durante_hash" and Path(path) == original:
            original.write_text("[Event Outro]", encoding="utf8")
        elif changed == "candidato_durante_hash" and Path(path) == source:
            source.write_text("[Event Outro]", encoding="utf8")
        elif changed == "original_depois" and Path(path) == source:
            original.write_text("[Event Outro]", encoding="utf8")
        return digest
    with patch.object(translation_library, "_hash_file", side_effect=hash_then_change):
        assert resolve_bundle_review(database, bundle).status == "unavailable"


def test_manifest_changed_while_comparing_makes_the_match_unavailable(tmp_path):
    from pathlib import Path
    from unittest.mock import patch
    from tradutor_pgn import translation_library
    source, bundle, database = _unlinked_manifest_bundle(tmp_path)
    conn = initialize_database(str(database))
    seed(conn, source)
    conn.close()
    manifest = bundle / "manifesto.json"
    real = translation_library._hash_file
    def hash_then_touch(path, should_cancel=None):
        digest = real(path, should_cancel)
        if Path(path) == source:
            manifest.write_bytes(manifest.read_bytes() + b"\n")
        return digest
    with patch.object(translation_library, "_hash_file", side_effect=hash_then_touch):
        assert resolve_bundle_review(database, bundle).status == "unavailable"


@pytest.mark.parametrize("source, target", [("en", "xx"), ("zz", "pt")])
def test_recorded_link_with_unknown_language_is_unlinked(tmp_path, source, target):
    from pathlib import Path
    from tradutor_pgn.translation_library_links import register_link
    from tradutor_pgn.translation_output import publish_translation_bundle
    original = tmp_path / "livro.pgn"
    original.write_text("original", encoding="utf8")
    def generate(path):
        Path(path).write_text("traduzido", encoding="utf8")
        return True
    bundle = publish_translation_bundle(str(original), target, str(tmp_path / "out"), generate, source_language=source)
    database = tmp_path / "cache.db"
    conn = initialize_database(str(database))
    seed(conn, original, source=source, target=target)
    register_link(conn, bundle.bundle_id, str(original), source, target)
    conn.commit()
    conn.close()
    assert resolve_bundle_review(database, bundle.bundle_dir).status == "unlinked"


def test_comparison_stops_at_the_first_candidate_that_changes(tmp_path):
    from pathlib import Path
    from unittest.mock import patch
    from tradutor_pgn import translation_library
    source, bundle, database = _legacy_with_source(tmp_path)
    other = _same_content(source, "copia")
    conn = initialize_database(str(database))
    seed(conn, source)
    seed(conn, other)
    conn.close()
    real = translation_library._hash_file
    candidates = []
    def hash_then_change(path, should_cancel=None):
        digest = real(path, should_cancel)
        if Path(path) != bundle / "livro.pgn":
            candidates.append(Path(path))
            Path(path).write_text("[Event Mudou]", encoding="utf8")
        return digest
    with patch.object(translation_library, "_hash_file", side_effect=hash_then_change):
        assert resolve_bundle_review(database, bundle).status == "unavailable"
    assert len(candidates) == 1
