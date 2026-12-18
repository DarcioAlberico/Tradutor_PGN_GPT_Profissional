from contextlib import closing

import pytest

from tradutor_pgn.database import initialize_database, record_occurrences, resolve_comment_ids, save_translation
from tradutor_pgn.occurrence_context import summarize_occurrence_contexts, format_occurrence_context_summary


FEN_ONE = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
FEN_TWO = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"


def test_repeated_text_in_two_positions_reports_known_unknown_and_no_paths(tmp_path):
    with closing(initialize_database(str(tmp_path / "db.sqlite"))) as conn:
        cur = conn.cursor()
        save_translation(cur, "Better is...", "Melhor é...", "pt", "en")
        ids = resolve_comment_ids(cur, "pt", ["Better is..."], "en")
        occurrence = [(i, 1, i, "Better is...") for i in range(1, 6)]
        record_occurrences(cur, "sensitive.pgn", occurrence, ids,
                           fens=[FEN_ONE, FEN_ONE.replace("0 1", "8 5"), FEN_TWO, None, "invalida"])
        result = summarize_occurrence_contexts(cur, ids["Better is..."])
        assert (result.total, result.known, result.unknown, result.distinct) == (5, 3, 2, 2)
        report = format_occurrence_context_summary(result)
        assert "2 posições" in report and "2 sem posição" in report
        assert "sensitive" not in report and "Better is" not in report


def test_empty_and_cancellation_do_not_fabricate_contexts(tmp_path):
    with closing(initialize_database(str(tmp_path / "db.sqlite"))) as conn:
        result = summarize_occurrence_contexts(conn.cursor(), 123)
        assert result.total == 0 and result.distinct == 0
        assert "sem ocorrências" in format_occurrence_context_summary(result).lower()
        with pytest.raises(RuntimeError, match="cancelado"):
            summarize_occurrence_contexts(conn.cursor(), 123,
                check_canceled=lambda: (_ for _ in ()).throw(RuntimeError("cancelado")))


def test_limits_number_of_distinct_positions_without_claiming_exact_total(tmp_path):
    with closing(initialize_database(str(tmp_path / "db.sqlite"))) as conn:
        cur = conn.cursor()
        save_translation(cur, "same", "igual", "pt", "en")
        ids = resolve_comment_ids(cur, "pt", ["same"], "en")
        record_occurrences(cur, "x.pgn", [(1, 1, 1, "same"), (2, 1, 2, "same")], ids,
                           fens=[FEN_ONE, FEN_TWO])
        result = summarize_occurrence_contexts(cur, ids["same"], limit=1)
        assert result.distinct == 1 and result.truncated and result.known == 2
        assert "pelo menos 1" in format_occurrence_context_summary(result)


class _RowsCursor:
    def __init__(self, fens):
        self._rows = [(fen,) for fen in fens]

    def execute(self, _sql, _params):
        return self

    def fetchmany(self, size):
        rows, self._rows = self._rows[:size], self._rows[size:]
        return rows


BOARD = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR"


@pytest.mark.parametrize("fen", [
    f"{BOARD} w KQkq - 0", f"{BOARD} w KQkq - 0 1 extra", f"{BOARD.replace('r', 'x', 1)} w KQkq - 0 1",
    "8/8/8/8/8/8/8 w - - 0 1", f"{BOARD} x KQkq - 0 1", f"{BOARD} w QK - 0 1", f"{BOARD} w KQkqX - 0 1",
    f"{BOARD} w KQkq e4 0 1", f"{BOARD} w KQkq i3 0 1", f"{BOARD} w KQkq - a 1", f"{BOARD} w KQkq - ² 1",
    f"{BOARD} w KQkq - 0 0", f"{BOARD} w KQkq - 0 00", f"{BOARD} w KQkq - 0 ¹", 42,
])
def test_malformed_positions_are_not_recognized(fen):
    result = summarize_occurrence_contexts(_RowsCursor([fen]), 1)
    assert (result.total, result.known, result.unknown, result.distinct) == (1, 0, 1, 0)


@pytest.mark.parametrize("fen", [
    f"{BOARD} b - - 0 1", f"{BOARD} w K - 12 30", f"{BOARD} w Kq c6 0 10", f"{BOARD} b k a3 0 1",
])
def test_well_formed_positions_are_recognized(fen):
    result = summarize_occurrence_contexts(_RowsCursor([fen]), 1)
    assert (result.total, result.known, result.distinct) == (1, 1, 1)


def test_positions_differing_only_in_move_counters_are_the_same():
    result = summarize_occurrence_contexts(
        _RowsCursor([f"{BOARD} w KQkq - 0 1", f"{BOARD} w KQkq - 7 9", f"{BOARD} b KQkq - 0 1"]), 1)
    assert (result.known, result.distinct) == (3, 2)
