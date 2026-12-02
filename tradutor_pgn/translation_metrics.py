"""Contadores locais dos eventos disponíveis, sem dados dos comentários."""

import json
import os
import threading
import uuid
from pathlib import Path

from .translation_events import BatchStarted, CommentsFailed, OutputWritten, RateLimited, RunFinished


class TranslationMetrics:
    def __init__(self):
        self._lock = threading.Lock()
        self._batches = 0
        self._comments = 0
        self._failures = {"rejected": 0, "provider_no_response": 0, "not_attempted": 0}
        self._published = 0
        self._limits = {"http_429": 0, "library_limit": 0}
        self._outcome = None

    def record(self, event):
        with self._lock:
            if isinstance(event, BatchStarted):
                self._batches += 1
                self._comments += event.comments
            elif isinstance(event, CommentsFailed) and event.reason in self._failures:
                self._failures[event.reason] += event.count
            elif isinstance(event, OutputWritten):
                self._published += 1
            elif isinstance(event, RateLimited) and event.signal in self._limits:
                self._limits[event.signal] += 1
            elif isinstance(event, RunFinished):
                self._outcome = {"estado": event.outcome, "novas_traducoes": event.inserted_count,
                                 "comentarios_com_falha": event.failed_comments,
                                 "falhas_de_entrega": event.delivery_failures,
                                 "registro_gravado": event.record_saved}

    def snapshot(self, *, in_progress):
        with self._lock:
            return {
                "versao": 1,
                "em_andamento": bool(in_progress),
                "desfecho_observado": dict(self._outcome) if self._outcome is not None else None,
                "lotes_iniciados": self._batches,
                "comentarios_em_lotes": self._comments,
                "falhas_por_motivo": dict(self._failures),
                "pacotes_publicados": self._published,
                "limites_http_429": self._limits["http_429"],
                "limites_biblioteca": self._limits["library_limit"],
                "observacoes": [
                    "Contagens são baseadas nos eventos disponíveis, não no resultado integral da execução.",
                    "Comentários em lotes incluem cache e podem se repetir entre arquivos.",
                    "Falhas contam incrementos do worker, não tentativas HTTP nem falhas de entrega.",
                    "Sinais de limite cobrem apenas os motores Google experimentais.",
                    "Um observador pode perder eventos; ausência de eventos não prova ausência de falhas.",
                    "Desfecho nulo significa que nenhum evento final foi observado, não sucesso.",
                ],
            }


def write_metrics_report(path, snapshot):
    """Publica um relatório completo sem substituir um destino existente."""
    contents = json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    destination = Path(path)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    file = open(temporary, "x", encoding="utf-8", newline="\n")
    try:
        with file:
            file.write(contents)
        os.link(temporary, destination)
    finally:
        try:
            os.unlink(temporary)
        except OSError:
            pass
