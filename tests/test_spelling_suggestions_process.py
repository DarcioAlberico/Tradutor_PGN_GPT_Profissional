"""Real spawned workers exercise cancellation and the bounded IPC boundary."""

import json
import os
import threading
import time
import unicodedata

import pytest

from tradutor_pgn.spelling_suggestions_process import SpellingSuggestionService


def _send(connection, **message):
    connection.send_bytes(json.dumps(message).encode("utf-8"))


UNTRUSTED_REPLIES = {
    "mismatched-id": lambda request_id: [{"kind": "suggestion", "request_id": "0" * 32, "value": "peão"}],
    "wrong-kind": lambda request_id: [{"kind": "ready", "request_id": request_id, "value": "peão"}],
    "extra-key": lambda request_id: [{"kind": "suggestion", "request_id": request_id, "value": "peão", "x": 1}],
    "long-value": lambda request_id: [{"kind": "suggestion", "request_id": request_id, "value": "p" * 513}],
    "number-value": lambda request_id: [{"kind": "suggestion", "request_id": request_id, "value": 7}],
    "six-distinct": lambda request_id: [{"kind": "suggestion", "request_id": request_id, "value": value}
                                        for value in ("b", "c", "d", "e", "f")],
}


def controlled_worker(connection):
    _send(connection, kind="ready")
    while True:
        try:
            command = json.loads(connection.recv_bytes(8192))
        except EOFError:
            return
        request_id, word = command["request_id"], command["word"]
        if word == "crash":
            os._exit(7)
        if word == "malformed":
            connection.send_bytes(b"not json")
            continue
        if word == "huge":
            connection.send_bytes(b"x" * 9000)
            continue
        if word in UNTRUSTED_REPLIES:
            _send(connection, kind="suggestion", request_id=request_id, value="posição")
            for reply in UNTRUSTED_REPLIES[word](request_id):
                _send(connection, **reply)
            continue
        if word == "no-first":
            time.sleep(30)
        if word == "cpu-first":
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                pass
        values = ("posição", "posição", "posições", "oposição", "posicional", "posiciona", "six")
        unique = []
        for value in values:
            _send(connection, kind="suggestion", request_id=request_id, value=value)
            if word == "tail":
                time.sleep(30)
            time.sleep(.002)
            if value not in unique:
                unique.append(value)
            if len(unique) == 5:
                break
        _send(connection, kind="complete", request_id=request_id)


def never_ready_worker(connection):
    time.sleep(30)


def wait_until(predicate, timeout=8):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            pytest.fail("bounded suggestion work did not finish")
        time.sleep(.002)


def close_service(service):
    service.shutdown()
    service._thread.join(8)
    assert not service._thread.is_alive()


def service(**kwargs):
    return SpellingSuggestionService(worker_target=controlled_worker, startup_timeout=5,
                                     suggestion_timeout=.15, **kwargs)


def test_prefix_is_delivered_before_tail_and_hard_deadline_stops_owned_child():
    worker = service()
    updates = []
    try:
        worker.submit("one", "tail", updates.append)
        wait_until(lambda: any(update.suggestions for update in updates))
        process = worker._process
        assert process is not None and process.is_alive()
        assert updates[-1].suggestions == ("posição",)
        wait_until(lambda: updates[-1].state == "timed_out")
        assert updates[-1].suggestions == ("posição",)
        wait_until(lambda: not process.is_alive())
    finally:
        close_service(worker)


def test_real_process_ranking_deduplication_and_five_option_limit():
    worker = service()
    updates = []
    try:
        worker.submit("one", "normal", updates.append)
        wait_until(lambda: updates and updates[-1].state == "complete")
        assert updates[-1].suggestions == ("posição", "posições", "oposição", "posicional", "posiciona")
        prefixes = [update.suggestions for update in updates if update.state == "partial"]
        assert prefixes[0] == ("posição",)
        assert all(prefixes[index + 1][:len(prefix)] == prefix for index, prefix in enumerate(prefixes[:-1]))
    finally:
        close_service(worker)


@pytest.mark.parametrize("word", ["no-first", "cpu-first", "crash", "malformed", "huge"])
def test_no_first_yield_crash_and_untrusted_ipc_are_bounded_and_can_retry(word):
    worker = service()
    updates, retry = [], []
    try:
        worker.submit("one", word, updates.append)
        expected = "timed_out" if word in {"no-first", "cpu-first"} else "unavailable"
        wait_until(lambda: updates and updates[-1].state == expected)
        assert updates[-1].suggestions == ()
        worker.submit("one", "normal", retry.append)
        wait_until(lambda: retry and retry[-1].state == "complete")
        assert retry[-1].suggestions[0] == "posição"
    finally:
        close_service(worker)


def test_startup_deadline_and_shutdown_do_not_wait_on_the_calling_thread():
    worker = SpellingSuggestionService(worker_target=never_ready_worker,
                                      startup_timeout=.1, suggestion_timeout=.1)
    updates = []
    try:
        started = time.monotonic()
        worker.submit("one", "normal", updates.append)
        assert time.monotonic() - started < .1
        wait_until(lambda: updates and updates[-1].state == "unavailable")
        worker.submit("one", "normal", updates.append)
        wait_until(lambda: worker._process is not None)
        process = worker._process
        started = time.monotonic()
        worker.shutdown()
        assert time.monotonic() - started < .1
        worker._thread.join(8)
        assert not worker._thread.is_alive() and not process.is_alive()
    finally:
        close_service(worker)


def test_two_owners_are_fifo_and_bursts_replace_only_own_pending_work():
    worker = service(max_pending=2)
    first, second, final, busy = [], [], [], []
    try:
        worker.submit("one", "tail", first.append)
        wait_until(lambda: first and first[-1].suggestions)
        process = worker._process
        worker.submit("two", "normal", second.append)
        for _ in range(30):
            worker.submit("three", "normal", final.append)
        worker.submit("four", "normal", busy.append)
        assert busy[-1].state == "busy"
        assert process.is_alive() and first[-1].state == "partial"
        assert len(worker._pending) == 2
        wait_until(lambda: second and second[-1].state == "complete")
        wait_until(lambda: final and final[-1].state == "complete")
        assert first[-1].state == "timed_out"
        assert sum(update.state == "complete" for update in final) == 1
    finally:
        close_service(worker)


def test_cancelling_active_owner_releases_slot_but_cancelling_another_owner_does_not():
    worker = service()
    first, second = [], []
    try:
        worker.submit("one", "no-first", first.append)
        wait_until(lambda: first and first[-1].state == "loading")
        worker.submit("two", "normal", second.append)
        worker.cancel("two")
        worker.cancel("one")
        wait_until(lambda: first[-1].state == "cancelled")
        assert not any(update.state == "complete" for update in second)
        worker.submit("two", "normal", second.append)
        wait_until(lambda: second and second[-1].state == "complete")
    finally:
        close_service(worker)


def test_oversized_tokens_do_not_start_a_process_or_leak_payload_on_failure():
    worker = service()
    updates = []
    try:
        worker.submit("one", "secret" * 1000, updates.append)
        assert updates[-1].state == "unavailable"
        assert updates[-1].suggestions == () and worker._process is None
        assert "secret" not in repr(updates)
    finally:
        close_service(worker)


def test_failed_spawn_is_visible_without_killing_coordinator(monkeypatch):
    from multiprocessing.context import SpawnProcess
    starts = []
    original = SpawnProcess.start

    def observe_start(process):
        starts.append(process)
        original(process)

    monkeypatch.setattr(SpawnProcess, "start", observe_start)
    worker = SpellingSuggestionService(worker_target=lambda connection: None)
    updates = []
    try:
        worker.submit("one", "normal", updates.append)
        wait_until(lambda: updates and updates[-1].state == "unavailable")
        assert worker._thread.is_alive()
        assert starts == []  # Windows must not create a child before target validation.
    finally:
        close_service(worker)


def test_replacing_shared_service_during_async_shutdown_never_overlaps_children():
    from tradutor_pgn import spelling_suggestions_process as process_module
    one, two = service(), service()
    first, second = [], []
    try:
        one.submit("one", "tail", first.append)
        wait_until(lambda: first and first[-1].suggestions)
        owned = one._process
        # Model a new service requested while the previous one's asynchronous
        # cleanup is still pending. Even independent owners share the OS slot.
        two.submit("two", "normal", second.append)
        wait_until(lambda: second and second[-1].state == "loading")
        assert process_module._child_slot.acquire(blocking=False) is False
        one.shutdown()
        wait_until(lambda: second and second[-1].state == "complete")
        assert not owned.is_alive()
    finally:
        close_service(one)
        close_service(two)


def test_an_incomplete_ipc_receive_cannot_bypass_the_deadline(monkeypatch):
    from tradutor_pgn import spelling_suggestions_process as process_module
    entered, release = threading.Event(), threading.Event()
    original = process_module._receive

    def incomplete_read(connection):
        message = original(connection)
        if message.get("kind") == "suggestion":
            entered.set()
            release.wait(3)
        return message

    monkeypatch.setattr(process_module, "_receive", incomplete_read)
    worker = service()
    updates = []
    try:
        worker.submit("one", "tail", updates.append)
        assert entered.wait(5)
        started = time.monotonic()
        wait_until(lambda: updates and updates[-1].state in {"timed_out", "unavailable"}, timeout=1.5)
        assert time.monotonic() - started < 1.5
    finally:
        release.set()
        close_service(worker)


def test_real_spylls_sequences_match_legacy_for_accents_compounds_and_nfd():
    from tradutor_pgn.prose_spellcheck import load_dictionary, spelling_suggestions
    dictionary = load_dictionary("pt")
    assert dictionary is not None
    words = ("posiçao", "peao", "contra-jogo", "posic\u0327ao")
    expected = [spelling_suggestions(unicodedata.normalize("NFC", word), dictionary) for word in words]
    worker = SpellingSuggestionService(suggestion_timeout=5)
    try:
        for word, ranked in zip(words, expected):
            updates = []
            worker.submit("one", word, updates.append)
            wait_until(lambda: updates and updates[-1].state in {"complete", "timed_out", "unavailable"}, timeout=12)
            assert updates[-1].state == "complete"
            assert updates[-1].suggestions == ranked
    finally:
        close_service(worker)


@pytest.mark.parametrize("word", sorted(UNTRUSTED_REPLIES))
def test_untrusted_reply_keeps_the_received_prefix_and_ends_unavailable(word):
    worker = service()
    updates = []
    try:
        worker.submit("one", word, updates.append)
        wait_until(lambda: updates and updates[-1].state == "unavailable")
        expected = ("posição", "b", "c", "d", "e") if word == "six-distinct" else ("posição",)
        assert updates[-1].suggestions == expected
        assert [update.state for update in updates if update.state == "complete"] == []
    finally:
        close_service(worker)


def test_resubmitting_the_active_owner_cancels_its_running_word():
    worker = service()
    first, second = [], []
    try:
        worker.submit("one", "tail", first.append)
        wait_until(lambda: first and first[-1].suggestions)
        worker.submit("one", "normal", second.append)
        wait_until(lambda: second and second[-1].state == "complete")
        assert first[-1].state == "cancelled" and first[-1].suggestions == ("posição",)
    finally:
        close_service(worker)


def test_submit_after_shutdown_is_refused_on_the_calling_thread():
    worker = service()
    close_service(worker)
    updates = []
    worker.submit("one", "normal", updates.append)
    assert [(update.state, update.suggestions) for update in updates] == [("unavailable", ())]
    assert worker._process is None


class FakeConnection:
    """The worker side of the pipe, fed by a list of requests."""

    def __init__(self, *commands):
        self.inbound = [json.dumps(command).encode("ascii") for command in commands]
        self.sent = []
        self.closed = False

    def send_bytes(self, payload):
        self.sent.append(json.loads(payload))

    def recv_bytes(self, maxlength):
        if not self.inbound:
            raise EOFError
        return self.inbound.pop(0)

    def poll(self, timeout=0):
        return bool(self.inbound)

    def close(self):
        self.closed = True


class FakeDictionary:
    def __init__(self, values):
        self.values = values
        self.words = []

    def suggest(self, word):
        self.words.append(word)
        yield from self.values


def request(word="peao", request_id="a" * 32, **extra):
    return {"word": word, "request_id": request_id, "language": "pt", **extra}


def run_worker(monkeypatch, dictionary, *commands):
    from tradutor_pgn import prose_spellcheck, spelling_suggestions_process
    monkeypatch.setattr(prose_spellcheck, "load_dictionary", lambda language: dictionary)
    connection = FakeConnection(*commands)
    spelling_suggestions_process._suggestion_worker(connection)
    assert connection.closed
    return connection.sent


def test_worker_streams_five_distinct_suggestions_per_request_until_eof(monkeypatch):
    dictionary = FakeDictionary(["peão", "peão", "pião", "pau", "peia", "pena", "sexta"])
    sent = run_worker(monkeypatch, dictionary, request(), request("piao", "b" * 32))
    expected = [{"kind": "suggestion", "request_id": "a" * 32, "value": value}
                for value in ("peão", "pião", "pau", "peia", "pena")]
    assert sent[0] == {"kind": "ready"}
    assert sent[1:7] == [*expected, {"kind": "complete", "request_id": "a" * 32}]
    assert sent[7:] == [{**message, "request_id": "b" * 32} for message in sent[1:7]]
    assert dictionary.words == ["peao", "piao"]


def test_worker_without_dictionary_never_reports_ready(monkeypatch):
    assert run_worker(monkeypatch, None, request()) == []


@pytest.mark.parametrize("command", [
    request(extra="x"), request(language="en"), request(word=""), request(word="p" * 129),
    request(word=7), request(request_id="a" * 31), request(request_id=None),
])
def test_worker_stops_on_a_malformed_request(monkeypatch, command):
    dictionary = FakeDictionary(["peão"])
    assert run_worker(monkeypatch, dictionary, command, request()) == [{"kind": "ready"}]
    assert dictionary.words == []


def test_worker_accepts_the_longest_allowed_word(monkeypatch):
    sent = run_worker(monkeypatch, FakeDictionary([]), request(word="p" * 128))
    assert sent == [{"kind": "ready"}, {"kind": "complete", "request_id": "a" * 32}]


@pytest.mark.parametrize("bad", [7, "", "p" * 513])
def test_worker_stops_on_an_untrusted_dictionary_value(monkeypatch, bad):
    sent = run_worker(monkeypatch, FakeDictionary(["peão", bad, "pião"]), request(), request())
    assert sent == [{"kind": "ready"}, {"kind": "suggestion", "request_id": "a" * 32, "value": "peão"}]


class StubbornProcess:
    """A child that ignores `terminate`, and `kill` too when `immortal`."""
    pid = 1

    def __init__(self, immortal):
        self.immortal, self.alive, self.signals = immortal, True, []

    def is_alive(self):
        return self.alive

    def terminate(self):
        self.signals.append("terminate")

    def kill(self):
        self.signals.append("kill")
        self.alive = self.immortal

    def join(self, timeout=None):
        pass


def test_a_child_that_ignores_terminate_is_killed():
    worker = service()
    child = worker._process = StubbornProcess(immortal=False)
    worker._stop_child()
    assert child.signals == ["terminate", "kill"]
    assert worker._process is None
    close_service(worker)


def test_a_child_that_survives_kill_closes_the_service_to_new_work():
    worker = service()
    child = worker._process = StubbornProcess(immortal=True)
    with pytest.raises(RuntimeError, match="did not stop"):
        worker._stop_child()
    assert worker._process is child
    updates = []
    worker.submit("one", "peao", updates.append)
    assert [update.state for update in updates] == ["unavailable"]
    child.alive = False
    close_service(worker)
