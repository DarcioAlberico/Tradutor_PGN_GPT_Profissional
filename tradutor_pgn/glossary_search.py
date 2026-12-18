"""Busca de regras por campos sem alterar a semântica dos termos livres."""

import operator
import re

from .glossary_ui_helpers import normalize_search_text

_FIELDS = {"original": 0, "substituicao": 1, "tipo": 2, "escopo": 3}
_COMPARISONS = {"": operator.eq, "=": operator.eq, "<": operator.lt,
                "<=": operator.le, ">": operator.gt, ">=": operator.ge}
_TOKEN = re.compile(r'[^\s"]+:"[^"]*"(?=\s|$)|\S+')
_PRIORITY = re.compile(r"(<=|>=|=|<|>)?([+-]?\d{1,18})\Z")
_DIAGNOSTICS = {"duplicada", "conflito", "validacao", "aviso", "sem-aviso"}
_CONFLICT_WARNINGS = {"Entrada duplicada.", "Mesmo original com substituição diferente."}


_OPERATORS = (*_FIELDS, "prioridade", "diagnostico")
_INVALID = ("invalid", None, False)


def _unquoted(value):
    """Valor sem as aspas que o cercam; None quando ha aspas soltas."""
    if value.startswith('"') and value.endswith('"') and len(value) > 2:
        return value[1:-1]
    return None if '"' in value else value


def _operator_term(name, value, negative):
    if name == "prioridade":
        match = _PRIORITY.fullmatch(value)
        if match is None:
            return _INVALID
        return (name, (_COMPARISONS[match[1] or ""], int(match[2])), negative)
    if name == "diagnostico" and value not in _DIAGNOSTICS:
        return _INVALID
    return (name, value, negative)


def _query_term(token):
    negative = token.startswith("-")
    name, separator, value = token[1 if negative else 0:].partition(":")
    if separator and name in _OPERATORS and value:
        value = _unquoted(value)
        if value is not None:
            return _operator_term(name, value, negative)
    return (None, token, False)


def parse_glossary_query(query):
    """Interpreta somente operadores conhecidos; demais palavras são literais."""
    return [_query_term(token) for token in _TOKEN.findall(normalize_search_text(query or ""))]


def _diagnostic_matches(value, warnings):
    return {"duplicada": "Entrada duplicada." in warnings,
            "conflito": "Mesmo original com substituição diferente." in warnings,
            "validacao": any(warning not in _CONFLICT_WARNINGS for warning in warnings),
            "aviso": bool(warnings), "sem-aviso": not warnings}[value]


def _term_matches(name, value, fields, priority, warnings):
    if name == "diagnostico":
        return _diagnostic_matches(value, warnings)
    if name == "prioridade":
        return value[0](priority, value[1])
    if name is None:
        return any(value in field for field in fields)
    if name == "escopo" and value == "*":
        return not fields[3]
    return value in fields[_FIELDS[name]]


def glossary_query_matches(terms, fields, priority, warnings=()):
    for name, value, negative in terms:
        if name == "invalid" or _term_matches(name, value, fields, priority, warnings) == negative:
            return False
    return True
