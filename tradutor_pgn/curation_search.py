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


def parse_curation_query(query):
    terms = []
    for token in _TOKEN.findall(normalize_search_text(query or "")):
        negative = token.startswith("-")
        name, separator, value = token[1 if negative else 0:].partition(":")
        if not separator or name not in _KNOWN or not value:
            terms.extend((None, literal, False) for literal in token.split())
            continue
        if value.startswith('"') and value.endswith('"') and len(value) > 2:
            value = value[1:-1]
        elif '"' in value:
            terms.extend((None, literal, False) for literal in token.split())
            continue
        if name in ("frequencia", "comentarios"):
            match = _NUMBER.fullmatch(value)
            if not match:
                terms.append(("invalid", None, False))
                continue
            value = (_OPERATORS[match[1] or ""], int(match[2]))
        elif (name == "situacao" and value not in ("ativa", "ignorada", "adiada")) or (
                name == "cobertura" and value not in ("sim", "nao")):
            terms.append(("invalid", None, False))
            continue
        terms.append((name, value, negative))
    return terms


def curation_query_matches(item, terms):
    for name, value, negative in terms:
        if name == "invalid":
            return False
        if name is None:
            fields = (item.get("old") or "", item.get("new") or "", item.get("rule_label") or "")
            matches = any(value in normalize_search_text(field) for field in fields)
        elif name in _FIELDS:
            matches = value in normalize_search_text(item.get(_FIELDS[name]) or "")
        elif name == "situacao":
            ignored, deferred = bool(item.get("ignored")), bool(item.get("deferred"))
            matches = {"ativa": not ignored and not deferred, "ignorada": ignored, "adiada": deferred}[value]
        elif name == "cobertura":
            matches = (item.get("rule_produces") == item["new"]) == (value == "sim")
        else:
            number = item.get("count" if name == "frequencia" else "lines")
            if type(number) is not int or number < 0:
                return False
            matches = value[0](number, value[1])
        if matches == negative:
            return False
    return True
