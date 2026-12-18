"""Explicações estruturadas das regras aplicadas pelo motor existente."""

from dataclasses import dataclass
from contextlib import closing
from pathlib import Path
from bisect import bisect_left
import sqlite3

from .database import AutomaticRulesCanceled, _iter_automatic_rule_rows

from .glossario import (
    GLOSSARY_RULE_AUTOMATIC,
    apply_all_substitutions,
    filter_glossary_entries_by_type,
    find_glossary_matches,
    order_rules_by_specificity,
    rule_priority,
    versioned_rules,
)


@dataclass(frozen=True)
class AppliedMatch:
    pattern: str
    configured_replacement: str
    matched: str
    replacement: str
    priority: int
    start: int
    end: int
    order: int


@dataclass(frozen=True)
class SuppressedMatch:
    pattern: str
    configured_replacement: str
    matched: str
    start: int
    end: int
    priority: int
    winner: AppliedMatch
    reason: str


@dataclass(frozen=True)
class Explanation:
    text: str
    matches: tuple[AppliedMatch, ...]
    suppressed: tuple[SuppressedMatch, ...] = ()
    truncated: bool = False
    analyzed_suppression: bool = False


@dataclass(frozen=True)
class SimulationItem:
    text: str
    source_language: str | None
    target_language: str | None
    reference: int | None = None


@dataclass(frozen=True)
class SimulationExample:
    item: SimulationItem
    before: str
    after: str


@dataclass(frozen=True)
class SimulationPair:
    source_language: str | None
    target_language: str
    scanned: int
    changed: int


@dataclass(frozen=True)
class SimulationResult:
    scanned: int
    changed: int
    unchanged: int
    examples: tuple[SimulationExample, ...]
    pairs: tuple[SimulationPair, ...] = ()


class SimulationCanceled(Exception):
    """A simulação foi cancelada e seus resultados parciais foram descartados."""


def format_simulation_summary(result):
    """Resume a fotografia analisada, sem inferir impacto em textos futuros."""
    if not result.scanned:
        return "Nenhuma tradução pendente foi encontrada para os filtros selecionados."
    percent = result.changed * 100 // result.scanned
    lines = [f"{result.changed} de {result.scanned} traduções analisadas teriam resultado diferente ({percent}%)."]
    if result.pairs:
        lines.append("Por par de idiomas:")
        for pair in result.pairs[:10]:
            lines.append(f"  {pair.source_language or '?'} → {pair.target_language}: {pair.changed} de {pair.scanned}.")
        if len(result.pairs) > 10:
            lines.append(f"  Mais {len(result.pairs) - 10} par(es) não exibidos.")
    omitted = result.changed - len(result.examples)
    if omitted > 0:
        lines.append(f"{omitted} exemplo(s) de alterações não exibidos.")
    return "\n".join(lines)


def format_simulation_examples(result):
    def shorten(value):
        return value if len(value) <= 160 else value[:159] + "…"

    def format_one(example):
        item = example.item
        header = (f"Comentário #{item.reference} ({item.source_language or '?'} → {item.target_language}):\n"
                  if item.reference is not None else "")
        return f"{header}Atual: {shorten(example.before)}\nCom a edição: {shorten(example.after)}"

    return "\n\n".join(format_one(example) for example in result.examples)


def _require_non_negative_int(value, message):
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(message)


def _raise_if_canceled(should_cancel):
    if should_cancel is not None and should_cancel():
        raise SimulationCanceled()


def _item_pair(item):
    if not item.target_language:
        raise ValueError("A simulação precisa do idioma de destino de cada texto")
    return (item.source_language, item.target_language)


def _automatic_rules_for_pair(before_entries, after_entries, pair):
    return tuple(versioned_rules(filter_glossary_entries_by_type(
        entries, GLOSSARY_RULE_AUTOMATIC, *pair
    )) for entries in (before_entries, after_entries))


def simulate_rule_change(items, before_entries, after_entries, *, max_examples=10, should_cancel=None):
    """Compara o efeito das regras automáticas em um fluxo, sem gravar dados."""
    _require_non_negative_int(max_examples, "O limite de exemplos deve ser um inteiro não negativo")
    _raise_if_canceled(should_cancel)
    before_entries, after_entries = list(before_entries), list(after_entries)
    cached = {}
    pair_counts = {}
    scanned = changed = 0
    examples = []
    def check_cancel():
        _raise_if_canceled(should_cancel)
    cancel_check = check_cancel if should_cancel is not None else None
    for item in items:
        check_cancel()
        pair = _item_pair(item)
        if pair not in cached:
            cached[pair] = _automatic_rules_for_pair(before_entries, after_entries, pair)
        old_rules, new_rules = cached[pair]
        before = apply_all_substitutions(item.text, old_rules, _check_cancel=cancel_check)
        after = apply_all_substitutions(item.text, new_rules, _check_cancel=cancel_check)
        scanned += 1
        counts = pair_counts.setdefault(pair, [0, 0])
        counts[0] += 1
        if before != after:
            changed += 1
            counts[1] += 1
            if len(examples) < max_examples:
                examples.append(SimulationExample(item, before, after))
    _raise_if_canceled(should_cancel)
    pairs = tuple(SimulationPair(source, target, counts[0], counts[1])
                  for (source, target), counts in pair_counts.items())
    return SimulationResult(scanned, changed, scanned - changed, tuple(examples), pairs)


def simulate_database_rule_change(path, before_entries, after_entries, *, max_examples=10,
                                  target_language=None, source_language=None,
                                  should_cancel=None, progress_callback=None):
    """Compara regras nas traduções pendentes, abrindo o banco somente para leitura."""
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        rows = _iter_automatic_rule_rows(conn.cursor(), target_language,
                                         source_language=source_language, only_pending=True,
                                         should_cancel=should_cancel, progress_callback=progress_callback)

        def items():
            try:
                for row in rows:
                    yield SimulationItem(row[2], row[3], row[4], row[0])
            except AutomaticRulesCanceled as exc:
                raise SimulationCanceled() from exc

        return simulate_rule_change(items(), before_entries, after_entries,
                                    max_examples=max_examples, should_cancel=should_cancel)


def _earlier_overlaps(winners, starts, start, end, order):
    """Ocorrencias vencedoras de regras anteriores que cobrem [start, end)."""
    position = max(0, bisect_left(starts, start) - 1)
    overlaps = []
    while position < len(winners) and winners[position].start < end:
        winner = winners[position]
        if winner.end > start and winner.order < order:
            overlaps.append(winner)
        position += 1
    return overlaps


def _suppression_reason(winner, pattern, priority):
    if winner.priority > priority:
        return "prioridade"
    return "especificidade" if len(winner.pattern) > len(pattern) else "ordem"


def _suppressed_matches(text, ordered, matches, max_suppressed, should_cancel):
    """Candidatas bloqueadas por sobreposicao e se a lista foi cortada no limite."""
    winners = sorted(matches, key=lambda match: match.start)
    starts = [winner.start for winner in winners]
    suppressed = []
    for order, rule in enumerate(ordered):
        _raise_if_canceled(should_cancel)
        for start, end in find_glossary_matches(text, rule[0]):
            overlaps = _earlier_overlaps(winners, starts, start, end, order)
            if not overlaps:
                continue
            if len(suppressed) >= max_suppressed:
                return suppressed, True
            winner = min(overlaps, key=lambda match: match.order)
            priority = rule_priority(rule)
            reason = _suppression_reason(winner, rule[0], priority)
            suppressed.append(SuppressedMatch(rule[0], rule[1], text[start:end], start, end, priority, winner, reason))
    return suppressed, False


def explain_substitutions(text, rules, *, include_suppressed=False, max_suppressed=100, should_cancel=None):
    _require_non_negative_int(max_suppressed, "O limite de ocorrências deve ser um inteiro não negativo")
    _raise_if_canceled(should_cancel)
    text = text or ""
    ordered = order_rules_by_specificity(rules)
    matches = []

    def record(rule, matched, replacement, start, end, order):
        matches.append(AppliedMatch(rule[0], rule[1], matched, replacement, rule_priority(rule), start, end, order))

    def check_cancel():
        _raise_if_canceled(should_cancel)

    result = apply_all_substitutions(text, ordered, order_by_specificity=False, _on_match=record,
                                     _check_cancel=check_cancel if should_cancel is not None else None)
    if not include_suppressed:
        return Explanation(result, tuple(matches))
    _raise_if_canceled(should_cancel)
    if not matches:
        return Explanation(result, (), (), False, True)
    suppressed, truncated = _suppressed_matches(text, ordered, matches, max_suppressed, should_cancel)
    return Explanation(result, tuple(matches), tuple(suppressed), truncated, True)


def _shorten_rule_text(value):
    return value if len(value) <= 100 else value[:99] + "…"


def _applied_rule_lines(matches, max_rules):
    counts = {}
    for match in matches:
        key = (match.pattern, match.configured_replacement, match.priority)
        counts[key] = counts.get(key, 0) + 1
    shorten = _shorten_rule_text
    lines = [f"{shorten(orig)!r} → {shorten(replacement)!r} · prioridade {priority} · {count} ocorrência(s)"
             for (orig, replacement, priority), count in list(counts.items())[:max(0, max_rules)]]
    remaining = len(counts) - len(lines)
    if remaining:
        lines.append(f"Mais {remaining} regra(s) aplicada(s).")
    if not lines:
        lines.append("Nenhuma regra foi aplicada.")
    return lines


def _blocked_line(blocked):
    shorten = _shorten_rule_text
    reason = (f"prioridade {blocked.winner.priority} > {blocked.priority}"
              if blocked.reason == "prioridade" else blocked.reason)
    return (f"{shorten(blocked.pattern)!r} → {shorten(blocked.configured_replacement)!r} "
            f"(caracteres {blocked.start + 1}–{blocked.end}) bloqueada por "
            f"{shorten(blocked.winner.pattern)!r} → {shorten(blocked.winner.configured_replacement)!r}: "
            f"{reason}.")


def _suppression_lines(explanation):
    shorten = _shorten_rule_text
    lines = ["\nOcorrências aplicadas no texto original:"]
    for match in sorted(explanation.matches, key=lambda match: match.start)[:10]:
        lines.append(f"Caracteres {match.start + 1}–{match.end}: {shorten(match.matched)!r} "
                     f"→ {shorten(match.replacement)!r}.")
    if len(explanation.matches) > 10:
        lines.append("Lista de ocorrências aplicada limitada às primeiras 10.")
    lines.append("\nCandidatas bloqueadas por sobreposição no texto original:")
    lines.extend(_blocked_line(blocked) for blocked in explanation.suppressed[:10])
    if not explanation.suppressed:
        lines.append("Nenhuma sobreposição bloqueada foi encontrada.")
    if explanation.truncated or len(explanation.suppressed) > 10:
        lines.append("Lista limitada; outras ocorrências podem existir.")
    lines.append("A análise cobre apenas ocorrências identificadas no texto original.")
    return lines


def format_explanation(explanation, max_rules=15):
    """Mostra regras efetivamente usadas, com limite para textos longos."""
    lines = _applied_rule_lines(explanation.matches, max_rules)
    if explanation.analyzed_suppression:
        lines.extend(_suppression_lines(explanation))
    return "\n".join(lines)
