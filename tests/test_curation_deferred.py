import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from tradutor_pgn import curation_state


def test_deferred_decision_is_persistent_private_and_mutually_exclusive(tmp_path):
    path = str(tmp_path / "settings.json")
    key = curation_state.candidate_key("livro.pgn", "en", "pt", "rook", "torre")
    curation_state.set_deferred(key, True, path=path)
    assert curation_state.deferred_keys(path) == {key}
    assert "rook" not in (tmp_path / "settings.json").read_text(encoding="utf-8")
    curation_state.set_ignored(key, True, path=path)
    assert curation_state.deferred_keys(path) == set()
    assert curation_state.ignored_keys(path) == {key}
    curation_state.set_deferred(key, True, path=path)
    assert curation_state.deferred_keys(path) == {key}
    assert not curation_state.ignored_keys(path)


def test_batch_restore_leaves_other_decisions_and_settings_intact(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"other": {"draft": "keep"}}), encoding="utf-8")
    keys = [curation_state.candidate_key(f"{i}.pgn", "en", "pt", "a", "b") for i in range(3)]
    for key in keys:
        curation_state.set_deferred(key, True, path=str(path))
    curation_state.restore_deferred(keys[:2], path=str(path))
    assert curation_state.deferred_keys(str(path)) == {keys[2]}
    assert json.loads(path.read_text(encoding="utf-8"))["other"] == {"draft": "keep"}


def test_guard_serializes_deferral_against_rule_creation(tmp_path):
    path = str(tmp_path / "settings.json")
    key = curation_state.candidate_key("a.pgn", "en", "pt", "a", "b")
    entered = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with curation_state.available_candidate(key, path=path):
            def defer():
                entered.set()
                curation_state.set_deferred(key, True, path=path)
            future = pool.submit(defer)
            assert entered.wait(2)
            assert not future.done()
        future.result(timeout=5)
    with pytest.raises(curation_state.CandidateDeferred):
        with curation_state.available_candidate(key, path=path):
            pass


def test_invalid_deferred_section_blocks_writes_without_losing_data(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"curation_deferred_v1": ["bad"]}', encoding="utf-8")
    before = path.read_bytes()
    key = curation_state.candidate_key("a.pgn", "en", "pt", "a", "b")
    with pytest.raises(ValueError):
        curation_state.set_deferred(key, True, path=str(path))
    assert path.read_bytes() == before


def test_stale_candidate_state_does_not_override_another_window_decision(tmp_path):
    path = str(tmp_path / "settings.json")
    key = curation_state.candidate_key("a.pgn", "en", "pt", "a", "b")
    curation_state.set_ignored(key, True, path=path)
    with pytest.raises(curation_state.DecisionChanged):
        curation_state.set_deferred(key, True, path=path, expected=(False, False))
    assert curation_state.ignored_keys(path) == {key}
    assert not curation_state.deferred_keys(path)


def test_overlapping_decisions_are_reported_without_modifying_settings(tmp_path):
    path = tmp_path / "settings.json"
    key = curation_state.candidate_key("a.pgn", "en", "pt", "a", "b")
    path.write_text(json.dumps({"curation_ignored_v1": [key], "curation_deferred_v1": [key]}), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError):
        curation_state.decision_keys(str(path))
    with pytest.raises(ValueError):
        curation_state.set_deferred(key, False, path=str(path))
    assert path.read_bytes() == before


def test_batch_restore_rejects_an_outdated_snapshot(tmp_path):
    path = str(tmp_path / "settings.json")
    first = curation_state.candidate_key("a.pgn", "en", "pt", "a", "b")
    second = curation_state.candidate_key("a.pgn", "en", "pt", "c", "d")
    curation_state.set_deferred(first, True, path=path)
    _, _, revision = curation_state.decision_snapshot(path)
    curation_state.set_deferred(second, True, path=path)
    with pytest.raises(curation_state.DecisionChanged):
        curation_state.restore_deferred([first], path=path, expected_revision=revision)
    assert curation_state.deferred_keys(path) == {first, second}


def test_stale_ignored_bulk_restore_cannot_overwrite_a_new_decision(tmp_path):
    path = str(tmp_path / "settings.json")
    key = curation_state.candidate_key("work.pgn", "en", "pt", "rook", "torre")
    curation_state.set_ignored(key, True, path=path)
    _, _, revision = curation_state.decision_snapshot(path)
    curation_state.set_ignored(key, False, path=path)
    curation_state.set_ignored(key, True, path=path)
    with pytest.raises(curation_state.DecisionChanged):
        curation_state.restore_ignored([key], path=path, expected_revision=revision)
    assert curation_state.ignored_keys(path) == {key}
