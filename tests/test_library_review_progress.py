from pathlib import Path

from tradutor_pgn.database import initialize_database, record_occurrences, resolve_comment_ids, save_translation, set_translation_verified_by_id
from tradutor_pgn.translation_library_links import bundle_review_progress, register_link
from tradutor_pgn.translation_output import publish_translation_bundle


def create_linked(tmp_path):
    original = tmp_path / "livro.pgn"
    original.write_text("original", encoding="utf8")
    def generate(path):
        Path(path).write_text("traduzido", encoding="utf8")
        return True
    bundle = publish_translation_bundle(str(original), "pt", str(tmp_path / "out"), generate, source_language="en")
    db = tmp_path / "cache.db"
    conn = initialize_database(str(db))
    register_link(conn, bundle.bundle_id, str(original), "en", "pt")
    for text in ("hello", "world"):
        save_translation(conn.cursor(), text, text, "pt", "en")
    ids = resolve_comment_ids(conn.cursor(), "pt", ["hello", "world"], "en")
    record_occurrences(conn.cursor(), str(original), [(1, 1, 1, "hello"), (2, 1, 2, "hello"), (3, 1, 3, "world")], ids)
    set_translation_verified_by_id(conn.cursor(), ids["hello"], True)
    conn.commit()
    conn.close()
    return db, Path(bundle.bundle_dir), Path(bundle.translated_path)


def test_progress_counts_distinct_comments_and_is_read_only(tmp_path):
    db, bundle, _ = create_linked(tmp_path)
    before = {p.name: p.read_bytes() for p in bundle.iterdir()}
    progress = bundle_review_progress(db, bundle)
    assert (progress.status, progress.total, progress.verified, progress.pending) == ("ready", 2, 1, 1)
    assert {p.name: p.read_bytes() for p in bundle.iterdir()} == before


def test_invalid_integrity_is_not_reported_as_zero_progress(tmp_path):
    db, bundle, translated = create_linked(tmp_path)
    translated.write_text("alterado", encoding="utf8")
    progress = bundle_review_progress(db, bundle)
    assert progress.status == "integrity"
    assert progress.total is None


def test_progress_reflects_subsequent_review_changes(tmp_path):
    db, bundle, _ = create_linked(tmp_path)
    conn = initialize_database(str(db))
    ids = resolve_comment_ids(conn.cursor(), "pt", ["world"], "en")
    set_translation_verified_by_id(conn.cursor(), ids["world"], True)
    conn.commit()
    conn.close()
    progress = bundle_review_progress(db, bundle)
    assert (progress.total, progress.verified, progress.pending) == (2, 2, 0)


def test_unlinked_package_does_not_fabricate_progress(tmp_path):
    db, bundle, _ = create_linked(tmp_path)
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(str(db))) as conn:
        conn.execute("DELETE FROM library_bundle_links")
        conn.commit()
    progress = bundle_review_progress(db, bundle)
    assert progress.status == "compatible"
    assert progress.total is None and progress.verified is None


def _ready_resolution(db, bundle):
    from tradutor_pgn.translation_library_links import resolve_bundle_review
    resolution = resolve_bundle_review(db, bundle)
    assert resolution.status == "ready"
    return resolution


def test_progress_refuses_a_link_replaced_after_resolution(tmp_path):
    from unittest.mock import patch
    from tradutor_pgn import translation_library_links as links
    db, bundle, _ = create_linked(tmp_path)
    other = links.ReviewResolution("ready", links.ReviewLink("outro.pgn", "en", "pt"))
    with patch.object(links, "resolve_bundle_review", return_value=other):
        assert bundle_review_progress(db, bundle) == links.ReviewProgress("unavailable")


def test_progress_cancel_after_link_check_skips_counting(tmp_path):
    from unittest.mock import patch
    from tradutor_pgn import translation_library_links as links
    db, bundle, _ = create_linked(tmp_path)
    resolution = _ready_resolution(db, bundle)
    calls = []
    def cancel():
        calls.append(1)
        return len(calls) >= 3
    with patch.object(links, "resolve_bundle_review", return_value=resolution), \
         patch("tradutor_pgn.database.get_review_status_counts") as counts:
        assert bundle_review_progress(db, bundle, should_cancel=cancel) == links.ReviewProgress("canceled")
    counts.assert_not_called()
    assert len(calls) == 3


def test_progress_discards_counts_if_manifest_changed_while_counting(tmp_path):
    from unittest.mock import patch
    from tradutor_pgn import database
    from tradutor_pgn.translation_library_links import ReviewProgress
    db, bundle, _ = create_linked(tmp_path)
    manifest = bundle / "manifesto.json"
    real = database.get_review_status_counts
    def count_and_touch(*args, **kwargs):
        result = real(*args, **kwargs)
        manifest.write_bytes(manifest.read_bytes() + b"\n")
        return result
    with patch.object(database, "get_review_status_counts", side_effect=count_and_touch):
        assert bundle_review_progress(db, bundle) == ReviewProgress("unavailable")


def test_progress_without_occurrences_left_is_not_zero_percent(tmp_path):
    import sqlite3
    from contextlib import closing
    from unittest.mock import patch
    from tradutor_pgn import translation_library_links as links
    db, bundle, _ = create_linked(tmp_path)
    resolution = _ready_resolution(db, bundle)
    with closing(sqlite3.connect(str(db))) as conn:
        conn.execute("DELETE FROM occurrences")
        conn.commit()
    with patch.object(links, "resolve_bundle_review", return_value=resolution):
        assert bundle_review_progress(db, bundle) == links.ReviewProgress("no_occurrences")


def test_progress_reports_every_count(tmp_path):
    from tradutor_pgn.translation_library_links import ReviewProgress
    db, bundle, _ = create_linked(tmp_path)
    progress = bundle_review_progress(db, bundle, should_cancel=lambda: False)
    assert progress == ReviewProgress("ready", 2, 1, 1, 0, 0, progress.pending_warnings)
    assert progress.pending_warnings is not None


def test_progress_with_unreadable_database_is_unavailable(tmp_path):
    from unittest.mock import patch
    from tradutor_pgn import translation_library_links as links
    db, bundle, _ = create_linked(tmp_path)
    resolution = _ready_resolution(db, bundle)
    with patch.object(links, "resolve_bundle_review", return_value=resolution):
        assert bundle_review_progress(tmp_path / "ausente.db", bundle) == links.ReviewProgress("unavailable")
        (bundle / "manifesto.json").write_text("{}", encoding="utf8")
        assert bundle_review_progress(db, bundle) == links.ReviewProgress("unavailable")


def test_progress_maps_each_count_to_its_field(tmp_path):
    from unittest.mock import patch
    from tradutor_pgn.translation_library_links import ReviewProgress
    db, bundle, _ = create_linked(tmp_path)
    counts = {"total": 15, "verified": 1, "pending": 2, "doubt": 3, "rejected": 4, "pending_warnings": 5}
    with patch("tradutor_pgn.database.get_review_status_counts", return_value=counts):
        progress = bundle_review_progress(db, bundle)
    assert progress == ReviewProgress("ready", 15, 1, 2, 3, 4, 5)
    assert progress.pending_without_warnings == -3
