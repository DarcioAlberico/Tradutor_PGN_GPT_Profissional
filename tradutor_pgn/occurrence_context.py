"""Diagnóstico agregado das posições registradas para um comentário repetido."""

from dataclasses import dataclass
import re

from .pgn_positions import fen_board_rows

CONTEXT_LIMIT = 10000


@dataclass(frozen=True)
class ContextSummary:
    total: int
    known: int
    unknown: int
    distinct: int
    truncated: bool


def _is_counter(field):
    return field.isascii() and field.isdigit()


def _valid_castling(field):
    return field == "-" or bool(re.fullmatch(r"K?Q?k?q?", field) and field)


def _valid_board(fen, field):
    return all(c in "12345678prnbqkPRNBQK/" for c in field) and fen_board_rows(fen) is not None


# Um teste para cada campo da FEN depois do tabuleiro, na ordem dos campos.
_FEN_FIELD_CHECKS = (
    lambda field: field in ("w", "b"),
    _valid_castling,
    lambda field: field == "-" or re.fullmatch(r"[a-h][36]", field) is not None,
    _is_counter,
    lambda field: _is_counter(field) and bool(field.strip("0")),
)


def _position_key(fen):
    if not isinstance(fen, str):
        return None
    fields = fen.split()
    if len(fields) != 6 or not _valid_board(fen, fields[0]):
        return None
    if not all(check(field) for check, field in zip(_FEN_FIELD_CHECKS, fields[1:])):
        return None
    return tuple(fields[:4])


def summarize_occurrence_contexts(cursor, comment_id, *, check_canceled=lambda: None, limit=CONTEXT_LIMIT):
    """Compara posições armazenadas sem alegar legalidade ou equivalência semântica."""
    if type(limit) is not int or limit < 1:
        raise ValueError("Limite inválido")
    check_canceled()
    cursor.execute("SELECT fen FROM occurrences WHERE comment_id = ?", (comment_id,))
    total = known = 0
    distinct = set()
    truncated = False
    while True:
        check_canceled()
        rows = cursor.fetchmany(500)
        if not rows:
            break
        for (fen,) in rows:
            total += 1
            key = _position_key(fen)
            if key is None:
                continue
            known += 1
            if key not in distinct:
                if len(distinct) < limit:
                    distinct.add(key)
                else:
                    truncated = True
    check_canceled()
    return ContextSummary(total, known, total - known, len(distinct), truncated)


def format_occurrence_context_summary(result):
    if not result.total:
        return "Sem ocorrências registradas para este comentário."
    prefix = "pelo menos " if result.truncated else ""
    return (f"{result.total} ocorrência(s) registrada(s): {result.known} com posição reconhecível, "
            f"{result.unknown} sem posição reconhecível.\n"
            f"{prefix}{result.distinct} posições distintas pelos quatro primeiros campos da FEN.\n\n"
            "A mesma tradução é compartilhada. Posições diferentes não provam sentidos diferentes; "
            "posições iguais não provam contexto igual. Dados ausentes ou incompletos não são comparados. "
            "A verificação não confirma legalidade nem examina o texto ou os lances vizinhos.")
