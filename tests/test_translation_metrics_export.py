import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from tradutor_pgn.translation_events import BatchStarted, CommentsFailed, OutputWritten, RateLimited, RunFinished
from tradutor_pgn.translation_metrics import TranslationMetrics, write_metrics_report


def test_aggregate_excludes_payload_and_does_not_double_count_failures(tmp_path):
    metrics = TranslationMetrics()
    metrics.record(BatchStarted(1, 1, 1, 1, 5))
    metrics.record(CommentsFailed(1, 1, 2, "provider_no_response"))
    metrics.record(OutputWritten("private-id", "pt", 2))
    metrics.record(RateLimited("google", "http_429"))
    result = metrics.snapshot(in_progress=True)
    assert result["lotes_iniciados"] == 1
    assert result["comentarios_em_lotes"] == 5
    assert result["falhas_por_motivo"]["provider_no_response"] == 2
    assert result["pacotes_publicados"] == 1 and result["limites_http_429"] == 1
    assert result["em_andamento"] is True and "private-id" not in json.dumps(result)
    path = tmp_path / "metrics.json"
    write_metrics_report(path, result)
    before = path.read_bytes()
    assert json.loads(before) == result
    with pytest.raises(FileExistsError):
        write_metrics_report(path, result)
    assert path.read_bytes() == before


def test_concurrent_events_and_snapshots_are_consistent():
    metrics = TranslationMetrics()
    def record(_item):
        for _ in range(200):
            metrics.record(CommentsFailed(1, 1, 1, "rejected"))
            snapshot = metrics.snapshot(in_progress=True)
            assert snapshot["falhas_por_motivo"]["rejected"] >= 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(record, range(4)))
    assert metrics.snapshot(in_progress=False)["falhas_por_motivo"]["rejected"] == 800


def test_finish_outcome_is_explicit_and_unknown_without_event():
    metrics = TranslationMetrics()
    assert metrics.snapshot(in_progress=False)["desfecho_observado"] is None
    metrics.record(RunFinished("failed", 3, 2, 1, False))
    report = metrics.snapshot(in_progress=False)
    assert report["desfecho_observado"] == {
        "estado": "failed", "novas_traducoes": 3, "comentarios_com_falha": 2,
        "falhas_de_entrega": 1, "registro_gravado": False,
    }
    report["desfecho_observado"]["estado"] = "changed"
    assert metrics.snapshot(in_progress=False)["desfecho_observado"]["estado"] == "failed"


def test_failed_metrics_write_does_not_leave_partial_report(tmp_path, monkeypatch):
    import tradutor_pgn.translation_metrics as module

    import builtins

    class InterruptedFile:
        def __init__(self, file):
            self.file = file

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.file.close()

        def write(self, text):
            self.file.write(text[:5])
            raise OSError("disco cheio")

    def interrupted_open(*args, **kwargs):
        return InterruptedFile(builtins.open(*args, **kwargs))

    monkeypatch.setattr(module, "open", interrupted_open, raising=False)
    destination = tmp_path / "metricas.json"
    with pytest.raises(OSError, match="disco cheio"):
        write_metrics_report(destination, {"ok": True})
    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []
