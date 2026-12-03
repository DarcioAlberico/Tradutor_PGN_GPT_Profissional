"""Filtro e apresentação limitada da prévia de importação do glossário."""
from .glossary_ui_helpers import normalize_search_text

STATUS_LABELS = {"all": "Todas", "new": "Novas", "duplicate": "Duplicadas",
                 "conflict": "Conflitantes", "invalid": "Inválidas"}
ROW_LABELS = {"new": "nova", "duplicate": "duplicada", "conflict": "conflitante", "invalid": "inválida"}
IMPORT_PAGE_SIZE = 50


def _entry_values(entry):
    return (entry.original_text, entry.replacement_text, entry.rule_type, entry.scope, str(entry.priority))


def filter_import_rows(rows, *, status="all", query=""):
    if status not in STATUS_LABELS:
        raise ValueError("Filtro de importação inválido")
    terms = normalize_search_text(query or "").split()
    result = []
    for row in rows:
        if status != "all" and row.status != status:
            continue
        if terms:
            values = [ROW_LABELS[row.status], row.message, repr(row.source)]
            if row.entry is not None:
                values.extend(_entry_values(row.entry))
            for reference in row.references:
                values.extend(_entry_values(reference.entry))
            fields = [normalize_search_text(value) for value in values]
            if not all(any(term in field for field in fields) for term in terms):
                continue
        result.append(row)
    return result


def page_import_rows(rows, page, *, page_size=IMPORT_PAGE_SIZE):
    if type(page_size) is not int or page_size < 1:
        raise ValueError("Tamanho de página inválido")
    pages = (len(rows) + page_size - 1) // page_size
    page = max(0, min(page, pages - 1)) if pages else 0
    return list(rows[page * page_size:(page + 1) * page_size]), page, pages


def _shown(value, limit=500):
    text = str(value)
    return repr(text[:limit]) + (" [texto truncado]" if len(text) > limit else "")


def _format_entry(entry):
    return (f"{_shown(entry.original_text)} → {_shown(entry.replacement_text)}; "
            f"fase={entry.rule_type}; escopo={entry.scope or 'global'}; prioridade={entry.priority}")


def format_import_row(row):
    header = f"{row.line_number}. {ROW_LABELS[row.status]}"
    if row.entry is None:
        return f"{header} — {_shown(row.source)}: {_shown(row.message)}"
    lines = [f"{header}\n  Importação: {_format_entry(row.entry)}"]
    for reference in row.references:
        origin = "Catálogo" if reference.origin == "catalog" else f"Entrada anterior {reference.line_number} da prévia"
        lines.append(f"  {origin}: {_format_entry(reference.entry)}")
    if row.references_omitted:
        lines.append(f"  Mais {row.references_omitted} referência(s) não exibidas.")
    return "\n".join(lines)


def format_import_comparison(row):
    """Return the imported row and its captured references as separate texts."""
    header = f"Linha {row.line_number} — {ROW_LABELS[row.status]}"
    if row.entry is None:
        imported = f"{header}\n{_shown(row.source)}\n{_shown(row.message)}"
    else:
        imported = f"{header}\n{_format_entry(row.entry)}"
        if row.message:
            imported += f"\n{_shown(row.message)}"
    references = []
    for reference in row.references:
        origin = "Catálogo" if reference.origin == "catalog" else f"Entrada anterior {reference.line_number} da prévia"
        references.append(f"{origin}: {_format_entry(reference.entry)}")
    if row.references_omitted:
        references.append(f"Mais {row.references_omitted} referência(s) não exibidas.")
    return imported, "\n\n".join(references) if references else "Nenhuma referência encontrada na prévia."
