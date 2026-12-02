from dataclasses import asdict
from pathlib import Path

from tradutor_pgn.translation_events import BatchStarted, CommentsFailed, OutputWritten, format_translation_event
from tradutor_pgn.translation_output import publish_translation_bundle


def test_publication_emits_typed_event_only_after_file_exists(tmp_path):
    source = tmp_path / "private-name.pgn"
    source.write_text("secret original", encoding="utf8")
    events = []
    def generate(path):
        Path(path).write_text("secret translation", encoding="utf8")
        return True
    def observe(event):
        assert list((tmp_path / "out").glob("*/manifesto.json"))
        events.append(event)
    result = publish_translation_bundle(str(source), "pt", str(tmp_path / "out"), generate,
                                        failed_comments=2, on_event=observe)
    assert result.status == "published"
    assert events == [OutputWritten(result.bundle_id, "pt", 2)]
    assert "2" in format_translation_event(events[0])
    assert "secret" not in str(asdict(events[0])) and "private-name" not in str(asdict(events[0]))


def test_failed_or_canceled_publication_emits_no_event(tmp_path):
    source = tmp_path / "source.pgn"
    source.write_text("original", encoding="utf8")
    events = []
    failed = publish_translation_bundle(str(source), "pt", str(tmp_path / "out"), lambda _path: False,
                                        on_event=events.append)
    canceled = publish_translation_bundle(str(source), "pt", str(tmp_path / "out"), lambda _path: False,
                                          is_canceled=lambda: True, on_event=events.append)
    assert failed.status == "failed" and canceled.status == "canceled" and events == []


def test_observer_failure_does_not_undo_success(tmp_path):
    source = tmp_path / "source.pgn"
    source.write_text("original", encoding="utf8")
    def generate(path):
        Path(path).write_text("translated", encoding="utf8")
        return True
    def failing(_event):
        raise RuntimeError("observer failed")
    result = publish_translation_bundle(str(source), "pt", str(tmp_path / "out"), generate, on_event=failing)
    assert result.status == "published" and Path(result.translated_path).read_text(encoding="utf8") == "translated"


def test_batch_and_failure_events_have_human_format_without_payload():
    batch = BatchStarted(1, 2, 3, 4, 5)
    failure = CommentsFailed(1, 3, 2, "not_attempted")
    assert "lote 3/4" in format_translation_event(batch)
    assert "não tentados" in format_translation_event(failure)
