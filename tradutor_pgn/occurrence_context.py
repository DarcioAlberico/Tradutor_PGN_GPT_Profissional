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


def _position_key(fen):
    if not isinstance(fen, str):
        return None
    fields = fen.split()
    if (len(fields) != 6 or any(c not in "12345678prnbqkPRNBQK/" for c in fields[0]) or
            fen_board_rows(fen) is None or fields[1] not in ("w", "b") or
            not (fields[2] == "-" or re.fullmatch(r"K?Q?k?q?", fields[2]) and fields[2]) or
            not (fields[3] == "-" or re.fullmatch(r"[a-h][36]", fields[3])) or
            not fields[4].isascii() or not fields[4].isdigit() or
            not fields[5].isascii() or not fields[5].isdigit() or not fields[5].strip("0")):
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
