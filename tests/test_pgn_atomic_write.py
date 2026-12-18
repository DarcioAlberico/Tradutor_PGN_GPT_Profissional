from unittest.mock import patch

import pytest

from tradutor_pgn.pgn_utils import write_pgn_pieces


def test_generator_failure_preserves_existing_file_and_cleans_temporary(tmp_path):
    target = tmp_path / "saida.pgn"
    target.write_bytes(b"original")

    def pieces():
        yield "parcial"
        raise OSError("disco cheio")

    with pytest.raises(OSError):
        write_pgn_pieces(str(target), pieces, "utf-8")
    assert target.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [target]


def test_failed_replace_does_not_publish_or_leave_temporary(tmp_path):
    target = tmp_path / "saida.pgn"
    with patch("tradutor_pgn.pgn_utils.os.replace", side_effect=OSError("sem permissao")):
        with pytest.raises(OSError):
            write_pgn_pieces(str(target), lambda: ["resultado"], "utf-8")
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []


def test_cancel_during_write_preserves_existing_file(tmp_path):
    from threading import Event
    from tradutor_pgn.pgn_utils import PgnWriteCanceled
    target = tmp_path / "saida.pgn"
    target.write_bytes(b"original")
    canceled = Event()
    def pieces():
        yield "primeira parte"
        canceled.set()
        yield "parte restante"
    with pytest.raises(PgnWriteCanceled):
        write_pgn_pieces(str(target), pieces, "utf-8", cancel_flag=canceled)
    assert target.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [target]


def test_generator_reports_cancellation_during_publication(tmp_path):
    from threading import Event
    from tradutor_pgn import pgn_utils
    target = tmp_path / "saida.pgn"
    target.write_bytes(b"original")
    canceled = Event()
    actual = pgn_utils.write_pgn_pieces
    def write_with_cancel(path, factory, *args, **kwargs):
        def pieces():
            for piece in factory():
                yield piece
                canceled.set()
        return actual(path, pieces, *args, **kwargs)
    messages = []
    with patch.object(pgn_utils, "write_pgn_pieces", side_effect=write_with_cancel):
        result = pgn_utils.generate_translated_pgn("unused", str(target), {}, [], messages.append,
                                                   content="1. e4 *", encoding="utf-8", cancel_flag=canceled)
    assert result is False
    assert target.read_bytes() == b"original"
    assert any("cancelada" in message.lower() for message in messages)
    assert not any("[ERRO]" in message for message in messages)


def test_unencodable_text_is_rewritten_in_utf8_and_both_changes_are_logged(tmp_path):
    from tradutor_pgn import pgn_utils
    target = tmp_path / "saida.pgn"
    messages = []
    def as_ascii(preferred, use_bom):
        return "ascii" if preferred == "cp1252" else "utf-8"
    with patch.object(pgn_utils, "_output_encoding", side_effect=as_ascii):
        used = write_pgn_pieces(str(target), lambda: ["1. e4 ", "{café}"], "cp1252", messages.append)
    assert used == "utf-8"
    assert target.read_bytes() == "1. e4 {café}".encode("utf-8")
    assert messages == [
        f"  - Codificacao de saida alterada de cp1252 para ascii, para o acento sobreviver a leitura: {target}",
        f"  - Codificacao de saida alterada para UTF-8: {target}",
    ]
    assert list(tmp_path.iterdir()) == [target]


def test_cancel_during_the_utf8_rewrite_preserves_existing_file(tmp_path):
    from threading import Event
    from tradutor_pgn import pgn_utils
    from tradutor_pgn.pgn_utils import PgnWriteCanceled
    target = tmp_path / "saida.pgn"
    target.write_bytes(b"original")
    canceled = Event()
    calls = []
    consumed_after_cancel = []
    def pieces():
        calls.append(1)
        yield "{café}"
        if len(calls) == 2:
            canceled.set()
        yield "resto"
        consumed_after_cancel.append("resto")
    with patch.object(pgn_utils, "_output_encoding", side_effect=lambda p, b: "ascii" if p == "cp1252" else "utf-8"):
        with pytest.raises(PgnWriteCanceled):
            write_pgn_pieces(str(target), pieces, "cp1252", cancel_flag=canceled)
    assert len(calls) == 2
    assert consumed_after_cancel == []
    assert target.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [target]


def test_unicode_input_writes_without_logging(tmp_path):
    target = tmp_path / "saida.pgn"
    messages = []
    assert write_pgn_pieces(str(target), lambda: ["{café}"], "utf-8", messages.append) == "utf-8"
    assert messages == []
    assert target.read_bytes() == "{café}".encode("utf-8")
