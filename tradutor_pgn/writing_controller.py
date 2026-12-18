"""One active check and one latest pending check per editor, without Tk.

Call submit/cancel/poll from the UI thread. Workers only enqueue immutable
events; poll is the sole delivery point. Closing an editor never closes the
application's shared assistant. The application owns service shutdown.
"""

from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
import hashlib
import threading
from typing import Iterator, Literal, Protocol
import uuid

from .writing_assistant import PortugueseWritingAssistant
from .spelling_suggestions_process import SuggestionSnapshot
from .writing_types import (
    AssistantStatus, WritingIssue, WritingRequest, WritingResult, WritingRevision, WritingRevisionChanged,
)


class AnalysisService(Protocol):
    def analyze(self, request: WritingRequest) -> WritingResult: ...
    def status(self) -> AssistantStatus: ...


_shared_lock = threading.Lock()
_shared_assistant: PortugueseWritingAssistant | None = None


def get_shared_writing_assistant() -> PortugueseWritingAssistant:
    """Application service, created lazily; construction never starts Java."""
    global _shared_assistant
    with _shared_lock:
        if _shared_assistant is None:
            _shared_assistant = PortugueseWritingAssistant()
        return _shared_assistant


def shutdown_shared_writing_assistant() -> None:
    """Application exit only; may wait for the owned sidecar, so use a worker."""
    global _shared_assistant
    with _shared_lock:
        assistant = _shared_assistant
        _shared_assistant = None
    if assistant is not None:
        assistant.shutdown()


@dataclass(frozen=True)
class WritingContext:
    window_id: str
    record_id: str
    target_language: str


@dataclass(frozen=True)
class WritingEvent:
    kind: Literal["status", "result", "error", "invalidated"]
    context: WritingContext
    text_version: int
    text_digest: str
    status: AssistantStatus | None = None
    result: WritingResult | None = None
    diagnostic: str = ""
    revision: WritingRevision | None = None


@dataclass(frozen=True)
class _Work:
    generation: int
    context: WritingContext
    request: WritingRequest
    digest: str

    def event(self, kind: Literal["status", "result", "error", "invalidated"], *,
              status: AssistantStatus | None = None, result: WritingResult | None = None,
              diagnostic: str = "") -> WritingEvent:
        return WritingEvent(kind, self.context, self.request.text_version, self.digest,
                            status, result, diagnostic, result.revision if result else None)


def _offers(result: WritingResult, issue: WritingIssue) -> bool:
    """The occurrence is still listed and still offers every option shown with it."""
    current = next((item for item in result.issues if item.issue_id == issue.issue_id), None)
    return current is not None and current.suggestions[:len(issue.suggestions)] == issue.suggestions


def _same_occurrence(result: WritingResult, issue: WritingIssue) -> WritingIssue | None:
    return next((item for item in result.issues if item.issue_id == issue.issue_id
                 and item.text_version == issue.text_version and item.start == issue.start
                 and item.end == issue.end and item.original == issue.original
                 and item.revision == issue.revision), None)


def _awaits_dictionary_suggestions(issue: WritingIssue) -> bool:
    return (issue.category == "SPELLING" and issue.provider == "spylls"
            and issue.suggestions_state != "complete")


def _extended_suggestions(shown: tuple[str, ...], values: tuple[str, ...]) -> tuple[str, ...] | None:
    # A retry replays the same ranked prefix; keep options already shown
    # until that replay catches up. Never replace a user's chosen option.
    if shown[:len(values)] == values:
        return shown
    if values[:len(shown)] != shown:
        return None
    return values


def _with_snapshot(result: WritingResult, issue_id: str, snapshot: SuggestionSnapshot) -> WritingResult | None:
    issue = next((item for item in result.issues if item.issue_id == issue_id), None)
    if issue is None:
        return None
    values = _extended_suggestions(issue.suggestions, snapshot.suggestions)
    if values is None:
        return None
    updated = replace(issue, suggestions=values, suggestions_state=snapshot.state)
    return replace(result, issues=tuple(updated if item.issue_id == issue_id else item
                                        for item in result.issues))


class WritingController:
    def __init__(self, assistant: AnalysisService | None = None, *, window_id: str | None = None) -> None:
        self._assistant = assistant if assistant is not None else get_shared_writing_assistant()
        self._window_id = window_id if window_id is not None else uuid.uuid4().hex
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="writing-analysis")
        self._lock = threading.RLock()
        self._generation = 0
        self._active: _Work | None = None
        self._pending: _Work | None = None
        self._latest: _Work | None = None
        self._events: deque[WritingEvent] = deque()
        self._last_status: AssistantStatus | None = None
        self._closed = False
        self._result: WritingResult | None = None
        self._suggestion_generation = 0
        self._selected_issue_id: str | None = None
        self._suggestion_owner = uuid.uuid4().hex
        self._suggestion_preparation: Callable[[], None] | None = None
        self._suggestion_preparing = False

    def submit(self, request: WritingRequest, *, record_id: str = "") -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("Writing controller is closed")
            self._generation += 1
            work = _Work(self._generation,
                         WritingContext(self._window_id, record_id, request.target_language),
                         request, hashlib.sha256(request.text.encode("utf-8")).hexdigest())
            self._latest = work
            self.cancel_suggestions()
            self._result = None
            self._events.clear()
            self._last_status = None
            if self._active is None:
                self._start(work)
            else:
                self._pending = work

    def _start(self, work: _Work) -> None:
        self._active = work
        initial = getattr(self._assistant, "analyze_initial", self._assistant.analyze)

        def analyze() -> WritingResult:
            try:
                revision = self._revision()
            except Exception:
                revision = None
            result = initial(work.request)
            return result if result.revision is not None else result.with_revision(revision)

        future = self._executor.submit(analyze)
        future.add_done_callback(lambda done: self._finished(work, done))

    def _revision(self) -> WritingRevision | None:
        revision = getattr(self._assistant, "suggestion_revision", None)
        return revision() if callable(revision) else None

    def _revision_current(self, result: WritingResult) -> bool:
        if result.mode == "unavailable" and not result.issues:
            return True
        try:
            return result.revision == self._revision()
        except Exception:
            return False

    def is_current_issue(self, issue: WritingIssue) -> bool:
        """Validate displayed references again, even without a newly queued event."""
        with self._lock:
            work, result = self._latest, self._result
            if self._closed or work is None or result is None or issue.revision != result.revision:
                return False
            try:
                issue.validate_for(work.request)
            except ValueError:
                return False
            return _offers(result, issue) and self._revision_current(result)

    @contextmanager
    def guard_issue(self, issue: WritingIssue) -> Iterator[None]:
        with self._lock:
            if not self.is_current_issue(issue):
                raise WritingRevisionChanged("Ocorrência desatualizada; aguarde nova análise.")
            guard = getattr(self._assistant, "guard_revision", None)
            result = self._result
            assert result is not None
            with guard(result.revision) if callable(guard) else nullcontext():
                if not self.is_current_issue(issue):
                    raise WritingRevisionChanged("Ocorrência desatualizada; aguarde nova análise.")
                yield

    def _finished(self, work: _Work, future: Future[WritingResult]) -> None:
        try:
            result = future.result()
            result.validate_for(work.request)
            status = AssistantStatus("failed" if result.mode == "unavailable" else "ready",
                                     result.mode, result.diagnostic,
                                     self._assistant.status().restart_attempted)
            event = work.event("result", result=result)
        except Exception:
            diagnostic = "Análise indisponível: falha no assistente local."
            status = AssistantStatus("failed", "unavailable", diagnostic)
            event = work.event("error", diagnostic=diagnostic)
        with self._lock:
            self._active = None
            if self._closed:
                return
            if self._latest is work:
                self._result = event.result
                self._events.append(work.event("status", status=status))
                self._events.append(event)
                self._last_status = status
            pending, self._pending = self._pending, None
            if pending is not None:
                self._start(pending)

    def request_suggestions(self, issue: WritingIssue, *, retry: bool = False) -> None:
        """Select one occurrence; preparation and token work stay outside Tk."""
        with self._lock:
            provider = getattr(self._assistant, "request_suggestions", None)
            selected = self._current_occurrence(issue)
            if selected is None:
                return
            work, issue = selected
            if not callable(provider) or not _awaits_dictionary_suggestions(issue):
                if self._selected_issue_id != issue.issue_id:
                    self.cancel_suggestions()
                return
            if not retry and self._selected_issue_id == issue.issue_id:
                return
            self.cancel_suggestions()
            self._selected_issue_id = issue.issue_id
            self._suggestion_preparation = self._suggestion_job(
                work, issue, self._suggestion_generation, provider)
            if not self._suggestion_preparing:
                self._suggestion_preparing = True
                self._executor.submit(self._prepare_suggestions)

    def _current_occurrence(self, issue: WritingIssue) -> tuple[_Work, WritingIssue] | None:
        work, result = self._latest, self._result
        if self._closed or work is None or result is None:
            return None
        current = _same_occurrence(result, issue)
        return None if current is None else (work, current)

    def _suggestion_job(self, work: _Work, issue: WritingIssue, generation: int,
                        provider: Callable[..., None]) -> Callable[[], None]:
        def receive(snapshot: SuggestionSnapshot) -> None:
            self._suggestions_received(work, issue.issue_id, generation, snapshot)

        def prepare() -> None:
            with self._lock:
                if not self._selection_current(work, generation):
                    return
            try:
                provider(work.request, issue, owner=self._suggestion_owner, emit=receive)
            except Exception:
                receive(SuggestionSnapshot((), "unavailable"))
            with self._lock:
                if not self._selection_current(work, generation):
                    cancel = getattr(self._assistant, "cancel_suggestions", None)
                    if callable(cancel):
                        cancel(self._suggestion_owner)

        return prepare

    def _selection_current(self, work: _Work, generation: int) -> bool:
        return not self._closed and self._latest is work and generation == self._suggestion_generation

    def _prepare_suggestions(self) -> None:
        while True:
            with self._lock:
                prepare, self._suggestion_preparation = self._suggestion_preparation, None
                if prepare is None:
                    self._suggestion_preparing = False
                    return
            prepare()

    def _suggestions_received(self, work: _Work, issue_id: str, generation: int,
                              snapshot: SuggestionSnapshot) -> None:
        with self._lock:
            result = self._result
            if (result is None or not self._selection_current(work, generation)
                    or self._selected_issue_id != issue_id):
                return
            updated = _with_snapshot(result, issue_id, snapshot)
            if updated is None:
                return
            self._result = updated
            self._result.validate_for(work.request)
            # Intermediate prefixes coalesce to the latest immutable snapshot.
            self._events = deque(event for event in self._events if event.kind != "result")
            self._events.append(work.event("result", result=self._result))

    def cancel_suggestions(self) -> None:
        with self._lock:
            self._suggestion_generation += 1
            self._selected_issue_id = None
            self._suggestion_preparation = None
            cancel = getattr(self._assistant, "cancel_suggestions", None)
            if callable(cancel):
                cancel(self._suggestion_owner)

    def poll(self) -> tuple[WritingEvent, ...]:
        """Drain current-context events. Safe after cancel or window destruction."""
        with self._lock:
            work = self._latest
            if self._closed or work is None:
                return ()
            if self._result is not None and not self._revision_current(self._result):
                self.submit(work.request, record_id=work.context.record_id)
                return (work.event("invalidated", diagnostic="Revisão alterada; atualizando análise."),)
            # Only grammar's global lifecycle is observable while working.
            # Completed status is derived from this request's own result.
            if self._active is work and work.request.grammar_enabled:
                status = self._assistant.status()
                if status.state in {"starting", "restarting"} and status != self._last_status:
                    self._events.append(work.event("status", status=status))
                    self._last_status = status
            events = tuple(self._events)
            self._events.clear()
            return events

    def cancel_context(self) -> None:
        """Logical cancellation; an in-flight provider is never interrupted."""
        with self._lock:
            self._generation += 1
            self._latest = self._pending = None
            self._result = None
            self.cancel_suggestions()
            self._events.clear()
            self._last_status = None

    def shutdown(self) -> None:
        """Stop this editor immediately, preserving the shared application service."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self.cancel_context()
            self._executor.shutdown(wait=False, cancel_futures=True)
