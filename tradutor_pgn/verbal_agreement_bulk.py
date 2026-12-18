"""Confirmar cada substituição verbal no contexto antes de alterar o livro."""

from dataclasses import replace


class VerbalPreviewCancelled(Exception):
    """A contextual preview was cancelled before any change."""


def _context_is_valid(preview, issue, request):
    return (request.grammar_enabled and issue.category == "VERBAL_AGREEMENT"
            and issue.state == "active" and issue.rule_id not in request.disabled_rule_ids
            and preview.original == issue.original
            and preview.replacement in issue.suggestions
            and preview.target_language == request.target_language)


def _confirms(item, issue, preview):
    """O mesmo problema, pela mesma regra, com a mesma sugestao."""
    return (item.state == "active" and item.category == "VERBAL_AGREEMENT"
            and item.rule_id == issue.rule_id and item.original == preview.original
            and preview.replacement in item.suggestions)


def _confirmed_row(row, preview, issue, request, assistant):
    """A linha so com os trechos que a gramatica reconfirma; None se nao sobra nenhum."""
    candidate = replace(request, text=row.text, text_version=row.revision,
                        source_text=row.source_text, glossary_terms=preview.glossary_terms)
    result = assistant.analyze(candidate)
    result.validate_for(candidate)
    if result.mode != "full" or result.diagnostic:
        raise ValueError("grammar unavailable")
    confirmed = {(item.start, item.end) for item in result.issues if _confirms(item, issue, preview)}
    spans = tuple(span for span in row.spans if span in confirmed)
    return replace(row, spans=spans) if spans else None


def filter_verbal_preview(preview, issue, request, assistant, *, cancelled=lambda: False):
    """Retain only protected-span candidates confirmed by the same grammar rule."""
    try:
        issue.validate_for(request)
        if not _context_is_valid(preview, issue, request):
            raise ValueError("invalid context")
        rows = []
        for row in preview.rows:
            if cancelled():
                raise VerbalPreviewCancelled()
            confirmed = _confirmed_row(row, preview, issue, request, assistant)
            if confirmed is not None:
                rows.append(confirmed)
        if cancelled():
            raise VerbalPreviewCancelled()
        return replace(preview, rows=tuple(rows))
    except VerbalPreviewCancelled:
        raise
    except Exception as error:
        raise ValueError("Não foi possível confirmar a concordância em todo o livro. Nada foi alterado.") from error
