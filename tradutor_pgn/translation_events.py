"""Eventos locais e formatadores para a execução de traduções."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class BatchStarted:
    file_index: int
    file_count: int
    batch_index: int
    batch_count: int
    comments: int


@dataclass(frozen=True)
class CommentsFailed:
    file_index: int
    batch_index: int
    count: int
    reason: Literal["rejected", "provider_no_response", "not_attempted"]


@dataclass(frozen=True)
class RateLimited:
    provider: str
    signal: Literal["http_429", "library_limit"]


@dataclass(frozen=True)
class OutputWritten:
    """Um pacote foi publicado; não contém caminho nem texto dos comentários."""

    bundle_id: str
    target_language: str
    failed_comments: int | None


@dataclass(frozen=True)
class RunFinished:
    """Desfecho calculado localmente para uma execução com registro iniciado."""

    outcome: Literal["completed", "failed", "canceled", "aborted", "crashed"]
    inserted_count: int
    failed_comments: int
    delivery_failures: int
    record_saved: bool


def format_translation_event(event):
    if isinstance(event, RunFinished):
        labels = {"completed": "concluída", "failed": "com falhas", "canceled": "cancelada",
                  "aborted": "interrompida", "crashed": "encerrada por erro"}
        return f"Execução {labels[event.outcome]}; {event.failed_comments} comentário(s) com falha."
    if isinstance(event, RateLimited):
        detail = "HTTP 429" if event.signal == "http_429" else "sinal de limite da biblioteca"
        return f"Motor {event.provider}: {detail}."
    if isinstance(event, BatchStarted):
        return (f"Arquivo {event.file_index}/{event.file_count}, lote {event.batch_index}/{event.batch_count}: "
                f"{event.comments} comentário(s).")
    if isinstance(event, CommentsFailed):
        reasons = {"rejected": "resposta recusada", "provider_no_response": "provedor sem resposta",
                   "not_attempted": "não tentados após interrupção"}
        return f"Arquivo {event.file_index}, lote {event.batch_index}: {event.count} falha(s) ({reasons[event.reason]})."
    if not isinstance(event, OutputWritten):
        raise TypeError("Evento de tradução desconhecido")
    failures = ("falhas não informadas" if event.failed_comments is None else
                f"{event.failed_comments} comentário(s) com falha")
    return f"Pacote {event.bundle_id} publicado para {event.target_language}; {failures}."


def emit_translation_event(observer, event):
    """Entrega de melhor esforço: uma exceção do observador não altera o fluxo."""
    if observer is not None:
        try:
            observer(event)
        except Exception:
            pass
