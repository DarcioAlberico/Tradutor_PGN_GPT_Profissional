"""Busca estruturada de candidatos de curadoria, sem alterar decisões."""
import operator
import re

from .glossary_ui_helpers import normalize_search_text

_FIELDS = {"antes": "old", "depois": "new", "regra": "rule_label"}
_OPERATORS = {"": operator.eq, "=": operator.eq, "<": operator.lt, "<=": operator.le,
              ">": operator.gt, ">=": operator.ge}
_TOKEN = re.compile(r'[^\s"]+:"[^"]*"(?=\s|$)|\S+')
_NUMBER = re.compile(r"(<=|>=|=|<|>)?(\d{1,18})\Z")
_KNOWN = frozenset((*_FIELDS, "situacao", "frequencia", "comentarios", "cobertura"))


_INVALID = ("invalid", None, False)
_CHOICES = {"situacao": ("ativa", "ignorada", "adiada"), "cobertura": ("sim", "nao")}


def _literal_terms(token):
    return [(None, literal, False) for literal in token.split()]


def _unquoted(value):
    """O valor sem as aspas que o cercam; None quando sobra aspa solta."""
    if value.startswith('"') and value.endswith('"') and len(value) > 2:
        return value[1:-1]
    return None if '"' in value else value


def _field_value(name, value):
    """O valor pronto para comparar, ou None quando o campo nao o aceita."""
    if name in ("frequencia", "comentarios"):
        match = _NUMBER.fullmatch(value)
        return (_OPERATORS[match[1] or ""], int(match[2])) if match else None
    if name in _CHOICES and value not in _CHOICES[name]:
        return None
    return value


def _token_terms(token):
    negative = token.startswith("-")
    name, separator, value = token[1 if negative else 0:].partition(":")
    if not separator or name not in _KNOWN or not value:
        return _literal_terms(token)
    value = _unquoted(value)
    if value is None:
        return _literal_terms(token)
    parsed = _field_value(name, value)
    if parsed is None:
        return [_INVALID]
    return [(name, parsed, negative)]


def parse_curation_query(query):
    terms = []
    for token in _TOKEN.findall(normalize_search_text(query or "")):
        terms.extend(_token_terms(token))
    return terms


def _situation_matches(item, value):
    ignored, deferred = bool(item.get("ignored")), bool(item.get("deferred"))
    return {"ativa": not ignored and not deferred, "ignorada": ignored, "adiada": deferred}[value]


def _literal_matches(item, value):
    fields = (item.get("old") or "", item.get("new") or "", item.get("rule_label") or "")
    return any(value in normalize_search_text(field) for field in fields)


def _number_matches(item, name, value):
    number = item.get("count" if name == "frequencia" else "lines")
    if type(number) is not int or number < 0:
        return None
    operation, limit = value
    return operation(number, limit)


def _term_matches(item, name, value):
    """Se o item atende o termo; None quando falta ao item o numero pedido."""
    if name is None:
        return _literal_matches(item, value)
    if name in _FIELDS:
        return value in normalize_search_text(item.get(_FIELDS[name]) or "")
    if name == "situacao":
        return _situation_matches(item, value)
    if name == "cobertura":
        return (item.get("rule_produces") == item["new"]) == (value == "sim")
    return _number_matches(item, name, value)


def curation_query_matches(item, terms):
    for name, value, negative in terms:
        if name == "invalid":
            return False
        matches = _term_matches(item, name, value)
        if matches is None or matches == negative:
            return False
    return True
