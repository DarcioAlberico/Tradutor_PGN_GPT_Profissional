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


def parse_glossary_query(query):
    """Interpreta somente operadores conhecidos; demais palavras são literais."""
    terms = []
    for token in _TOKEN.findall(normalize_search_text(query or "")):
        negative = token.startswith("-")
        name, separator, value = token[1 if negative else 0:].partition(":")
        if separator and name in (*_FIELDS, "prioridade", "diagnostico") and value:
            if value.startswith('"') and value.endswith('"') and len(value) > 2:
                value = value[1:-1]
            elif '"' in value:
                terms.append((None, token, False))
                continue
            if name == "prioridade":
                match = _PRIORITY.fullmatch(value)
                if match is None:
                    terms.append(("invalid", None, False))
                else:
                    terms.append((name, (_COMPARISONS[match[1] or ""], int(match[2])), negative))
            elif name == "diagnostico" and value not in _DIAGNOSTICS:
                terms.append(("invalid", None, False))
            else:
                terms.append((name, value, negative))
        else:
            terms.append((None, token, False))
    return terms


def glossary_query_matches(terms, fields, priority, warnings=()):
    for name, value, negative in terms:
        if name == "invalid":
            return False
        if name == "diagnostico":
            matches = {"duplicada": "Entrada duplicada." in warnings,
                       "conflito": "Mesmo original com substituição diferente." in warnings,
                       "validacao": any(warning not in _CONFLICT_WARNINGS for warning in warnings),
                       "aviso": bool(warnings), "sem-aviso": not warnings}[value]
        elif name == "prioridade":
            matches = value[0](priority, value[1])
        elif name is None:
            matches = any(value in field for field in fields)
        elif name == "escopo" and value == "*":
            matches = not fields[3]
        else:
            matches = value in fields[_FIELDS[name]]
        if matches == negative:
            return False
    return True
