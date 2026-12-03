from contextlib import closing
import os

from tradutor_pgn.database import (
    find_frequent_pending_warning, initialize_database, record_occurrences,
    resolve_comment_ids, save_translation, set_translation_verified_by_id,
)


def setup_data(tmp_path):
    conn = initialize_database(str(tmp_path / "cache.db"))
    cur = conn.cursor()
    for text in ("alpha", "beta", "gamma", "delta"):
        save_translation(cur, text, text, "pt", "en")
    ids = resolve_comment_ids(cur, "pt", ["alpha", "beta", "gamma", "delta"], "en")
    record_occurrences(cur, "a.pgn", [(1, 1, 1, "alpha"), (2, 1, 2, "beta"),
                                    (3, 1, 3, "beta")], ids)
    record_occurrences(cur, "b.pgn", [(1, 1, 1, "alpha"), (2, 1, 2, "alpha"),
                                    (3, 1, 3, "alpha")], ids)
    conn.commit()
    return conn, ids


def test_frequency_uses_current_file_or_all_and_excludes_current(tmp_path):
    conn, ids = setup_data(tmp_path)
    with closing(conn):
        cur = conn.cursor()
        assert find_frequent_pending_warning(cur, "pt") == (ids["alpha"], 4)
        assert find_frequent_pending_warning(cur, "pt", source_file=os.path.abspath("a.pgn")) == (ids["beta"], 2)
        assert find_frequent_pending_warning(cur, "pt", exclude_id=ids["alpha"]) == (ids["beta"], 2)
        assert find_frequent_pending_warning(cur, "pt", search_text="gamma") == (ids["gamma"], None)


def test_filters_verified_languages_and_warning_and_uses_deterministic_ties(tmp_path):
    conn, ids = setup_data(tmp_path)
    with closing(conn):
        cur = conn.cursor()
        set_translation_verified_by_id(cur, ids["alpha"], True)
        cur.execute("UPDATE comments SET quality_warning = 0 WHERE id = ?", (ids["beta"],))
        assert find_frequent_pending_warning(cur, "pt") == (ids["gamma"], None)
        assert find_frequent_pending_warning(cur, "pt", status_filter="verified") is None
        assert find_frequent_pending_warning(cur, "pt", source_language="fr") is None
        assert find_frequent_pending_warning(cur, "pt", source_file=os.path.abspath("a.pgn")) is None
