"""Apresentação e filtros da comparação de restauração do glossário."""
from dataclasses import dataclass
import json

from .glossary_ui_helpers import normalize_search_text

STATUS_LABELS = {"all": "Todas", "changed": "Alteradas", "removed": "Removidas", "added": "Adicionadas"}
STATUS_NAMES = {"changed": "Alterada", "removed": "Removida", "added": "Adicionada"}
RESTORE_PAGE_SIZE = 20


@dataclass(frozen=True)
class RestoreChange:
    kind: str
    current: object | None
    backup: object | None


def restore_changes(preview):
    return ([RestoreChange("changed", current, backup) for current, backup in preview.changed] +
            [RestoreChange("removed", entry, None) for entry in preview.removed] +
            [RestoreChange("added", None, entry) for entry in preview.added])


def filter_restore_changes(changes, *, kind="all", query=""):
    if kind not in STATUS_LABELS:
        raise ValueError("Filtro de restauração inválido")
    terms = normalize_search_text(query or "").split()
    result = []
    for change in changes:
        if kind != "all" and change.kind != kind:
            continue
        if terms:
            fields = [STATUS_NAMES[change.kind]]
            for entry in (change.current, change.backup):
                if entry is not None:
                    fields.extend((entry.original_text, entry.replacement_text, entry.rule_type,
                                   entry.scope, str(entry.priority), entry.stable_id))
            normalized = [normalize_search_text(field) for field in fields]
            if not all(any(term in field for field in normalized) for term in terms):
                continue
        result.append(change)
    return result


def page_restore_changes(changes, page, *, page_size=RESTORE_PAGE_SIZE):
    if type(page_size) is not int or page_size < 1:
        raise ValueError("Tamanho de página inválido")
    pages = (len(changes) + page_size - 1) // page_size
    page = max(0, min(page, pages - 1)) if pages else 0
    return list(changes[page * page_size:(page + 1) * page_size]), page, pages


def format_restore_entry(entry):
    if entry is None:
        return "(ausente)"
    def text(value):
        return json.dumps(value[:180], ensure_ascii=False) + (" [truncado]" if len(value) > 180 else "")
    return (f"{text(entry.original_text)} → {text(entry.replacement_text)} | "
            f"fase={entry.rule_type}; escopo={entry.scope or 'global'}; "
            f"prioridade={entry.priority}; posição={entry.position}; id={entry.stable_id}")
