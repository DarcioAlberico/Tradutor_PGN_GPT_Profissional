from contextlib import closing

import pytest

from tradutor_pgn.database import initialize_database, save_translation, resolve_comment_ids
from tradutor_pgn.review_session_identity import session_identity_hashes


def test_identity_fingerprints_capture_original_and_both_languages(tmp_path):
    with closing(initialize_database(str(tmp_path / "db.sqlite"))) as conn:
        cur = conn.cursor()
        save_translation(cur, "one", "um", "pt", "en")
        save_translation(cur, "two", "dois", "pt", "en")
        ids = resolve_comment_ids(cur, "pt", ["one", "two"], "en")
        saved = session_identity_hashes(cur, [ids["one"], ids["two"]])
        assert len(saved) == 2 and all(len(value) == 64 for value in saved)
        cur.execute("UPDATE comments SET translated_comment='nova tradução' WHERE id=?", (ids["one"],))
        assert session_identity_hashes(cur, [ids["one"], ids["two"]]) == saved
        cur.execute("UPDATE comments SET original_comment='other' WHERE id=?", (ids["one"],))
        assert session_identity_hashes(cur, [ids["one"], ids["two"]]) != saved
        cur.execute("DELETE FROM comments WHERE id=?", (ids["two"],))
        with pytest.raises(ValueError):
            session_identity_hashes(cur, [ids["one"], ids["two"]])


def test_fingerprints_are_unambiguous_for_nul_separators(tmp_path):
    with closing(initialize_database(str(tmp_path / "db.sqlite"))) as conn:
        cur = conn.cursor()
        save_translation(cur, "a", "um", "pt", "en")
        comment_id = resolve_comment_ids(cur, "pt", ["a"], "en")["a"]
        cur.execute("UPDATE comments SET original_comment=?, source_language=? WHERE id=?", ("a\0b", "c", comment_id))
        first = session_identity_hashes(cur, [comment_id])
        cur.execute("UPDATE comments SET original_comment=?, source_language=? WHERE id=?", ("a", "b\0c", comment_id))
        assert session_identity_hashes(cur, [comment_id]) != first
