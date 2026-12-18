"""Private loopback-only LanguageTool HTTP boundary and issue normalization."""

from collections.abc import Callable
import re
from typing import TYPE_CHECKING, Any
import unicodedata
from urllib.parse import SplitResult, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection
from urllib3.connectionpool import HTTPConnectionPool

from .writing_protection import ProtectedText
from .writing_types import AssistantStatus, IssueCategory, WritingIssue, WritingRequest

if TYPE_CHECKING:
    from .languagetool_process import LanguageToolProcess


EXPECTED_VERSION = "6.6"
_TERMINAL_ELLIPSIS = re.compile(
    r"(?P<space>[^\S\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029]+)(?P<dots>\.{3}|…)"
    r"[^\S\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029]*\Z"
)


class LanguageToolUnavailable(RuntimeError):
    """Safe diagnostic: never include request text, response bodies or URLs."""


def _owned_transport(verify_owner: Callable[[], bool]) -> HTTPAdapter:
    """Verify after TCP connect, before HTTP headers/body can leave the app.

    The pre-request PID check alone has a race if the child dies and a foreign
    service takes its port before requests connects. An established connection
    cannot be reassigned when a listener subsequently dies. Reconnects pass
    this guard too. urllib3 is the transport already provided by requests.
    """
    class OwnedConnection(HTTPConnection):
        def connect(self) -> None:
            super().connect()
            if not verify_owner():
                self.close()
                raise LanguageToolUnavailable("Concordância indisponível: processo local divergente.")

    class OwnedPool(HTTPConnectionPool):
        ConnectionCls = OwnedConnection

    adapter = HTTPAdapter(max_retries=0)
    # Copy the mapping: never change urllib3's process-wide pool classes.
    adapter.poolmanager.pool_classes_by_scheme = {
        **adapter.poolmanager.pool_classes_by_scheme, "http": OwnedPool,
    }
    return adapter


def _loopback_origin(parts: SplitResult, port: int | None) -> bool:
    return (parts.scheme == "http" and parts.hostname == "127.0.0.1"
            and port is not None and 1 <= port <= 65535)


def _bare_origin(parts: SplitResult) -> bool:
    return (parts.username is None and parts.password is None
            and parts.path in {"", "/"} and not parts.query and not parts.fragment)


def _local_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise ValueError("LanguageTool requires a canonical IPv4 loopback URL") from None
    if not (_loopback_origin(parts, port) and _bare_origin(parts)):
        raise ValueError("LanguageTool requires a canonical IPv4 loopback URL")
    return f"http://127.0.0.1:{port}"


_VERBAL_AGREEMENT_PREFIXES = ("PT_VERBAL_AGREEMENT", "PT_AGREEMENT_VERB")
_VERBAL_AGREEMENT_RULES = frozenset({
    "LINKING_VERB_PREDICATE_AGREEMENT", "GENERAL_VERB_AGREEMENT_ERRORS",
    "REFLEXIVE_VERB_SE_AGREEMENT", "CONCORDANCIA_SER_PLURAL", "CONCORDANCIA_QUALQUER",
})
_NOMINAL_AGREEMENT_PREFIXES = ("PT_AGREEMENT", "PT_NOMINAL_AGREEMENT")
_NOMINAL_AGREEMENT_RULES = frozenset({
    "GENERAL_GENDER_AGREEMENT_ERRORS", "GENERAL_NUMBER_AGREEMENT_ERRORS",
    "GENERAL_GENDER_NUMBER_AGREEMENT_ERRORS", "SER_ADJECTIVE_AGREEMENT", "TODOS_NUMBER_AGREEMENT",
    # LT 6.6: one pattern, feminine subject + ser/estar + masculine
    # adjective; the suggestion changes only the adjective's gender.
    "LIGACAO_ECG_V3",
})


def _agreement_category(rule_id: str) -> IssueCategory:
    if rule_id.startswith(_VERBAL_AGREEMENT_PREFIXES) or rule_id in _VERBAL_AGREEMENT_RULES:
        return "VERBAL_AGREEMENT"
    if rule_id.startswith(_NOMINAL_AGREEMENT_PREFIXES) or rule_id in _NOMINAL_AGREEMENT_RULES:
        return "NOMINAL_AGREEMENT"
    return "GRAMMAR"


def _category(rule: dict[str, Any]) -> IssueCategory:
    rule_id = rule["id"]
    category_id = rule["category"]["id"]
    issue_type = rule.get("issueType", "grammar")
    if issue_type == "misspelling" or category_id == "TYPOS":
        return "SPELLING"
    if issue_type == "duplication" or rule_id in {"PT_WORD_REPEAT_RULE", "WORD_REPEAT_RULE"}:
        return "REPEATED_WORD"
    if category_id == "PUNCTUATION":
        return "PUNCTUATION"
    return _agreement_category(rule_id)


def _only_capitalizes_initial(issue: WritingIssue) -> bool:
    return (issue.rule_id == "UPPERCASE_SENTENCE_START" and issue.original[0].islower()
            and bool(issue.suggestions)
            and all(value == issue.original[0].upper() + issue.original[1:]
                    for value in issue.suggestions))


def _sentence_start(text: str, end: int) -> int:
    return max((index + 1 for index, char in enumerate(text[:end])
                if char in ".!?…\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"), default=0)


def _only_name_masks(protected: ProtectedText, start: int, end: int) -> bool:
    ranges = [interval for interval in protected.ranges
              if interval.start < end and start < interval.end]
    return bool(ranges) and all(interval.kind in {"source_name", "glossary"} for interval in ranges)


def _no_visible_context(projected: str) -> bool:
    # Quotation marks and emoji can precede an initial word without supplying
    # lexical context. Combining marks belong to the masked word, except the
    # explicit emoji variation selector/ZWJ, which may remain visible.
    return all(char.isspace() or char in "\"'“”‘’«»()[]{}\ufe0f\u200d"
               or unicodedata.category(char) == "So"
               for char in projected)


def _artificial_sentence_start(issue: WritingIssue, protected: ProtectedText) -> bool:
    """Recognize capitalization whose initial lexical context was masked.

    Require an uppercase source/glossary word in the same original sentence,
    with no visible lexical context or technical masks before this issue.
    Original punctuation/line boundaries take precedence over the projection.
    No original/protected text is sent to the provider to establish this.
    """
    if not _only_capitalizes_initial(issue):
        return False
    start = _sentence_start(protected.original_text, issue.start)
    if not _only_name_masks(protected, start, issue.start):
        return False
    if not _no_visible_context(protected.projected_text[start:issue.start]):
        return False
    prefix = protected.original_text[start:issue.start]
    first_letter = next((char for char in prefix if char.isalpha()), "")
    return first_letter.isupper()


def _terminal_ellipsis_space(text: str) -> tuple[int, int, int] | None:
    """Span of the space before a terminal ellipsis that follows a word, and the ellipsis end."""
    match = _TERMINAL_ELLIPSIS.search(text)
    if match is None or match.start() == 0:
        return None
    before = text[match.start() - 1]
    if not (before.isalpha() or unicodedata.category(before).startswith("M")):
        return None
    start, end = match.span("space")
    return start, end, match.end("dots")


def _terminal_editorial_ellipsis(issue: WritingIssue, protected: ProtectedText) -> bool:
    """Keep a spaced, standalone terminal ellipsis as an editorial choice.

    LT 6.6 marks only the first dot of ``...``. Require exactly three dots
    (or one ellipsis character), a preceding word, and alternatives that do
    nothing except join that word to the ellipsis. Inline/quoted fragments,
    line breaks, other punctuation and other edits remain unclassified.
    """
    if issue.rule_id != "SPACE_BEFORE_PUNCTUATION2" or not issue.suggestions:
        return False
    text = protected.original_text
    space = _terminal_ellipsis_space(text)
    if space is None:
        return False
    start, end, dots_end = space
    if not (issue.start <= start < end < issue.end <= dots_end):
        return False
    if issue.original != text[issue.start:issue.end]:
        return False
    joined = issue.original[:start - issue.start] + issue.original[end - issue.start:]
    return all(value == joined for value in issue.suggestions)


_ENVELOPE = (("software", "name", "LanguageTool"), ("software", "version", EXPECTED_VERSION),
             ("language", "code", "pt-BR"))


def _valid_envelope(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    return (all(isinstance(payload.get(section), dict) and payload[section].get(key) == expected
                for section, key, expected in _ENVELOPE)
            and isinstance(payload.get("matches"), list))


def _utf16_boundaries(text: str) -> dict[int, int]:
    """Map each UTF-16 offset that ends a complete scalar to its Python index."""
    boundaries = {0: 0}
    units = 0
    for index, char in enumerate(text, 1):
        units += 2 if ord(char) > 0xFFFF else 1
        boundaries[units] = index
    return boundaries


def _match_span(match: dict[str, Any], boundaries: dict[int, int]) -> tuple[int, int]:
    offset, length = match.get("offset"), match.get("length")
    if type(offset) is not int or type(length) is not int or length <= 0:
        raise ValueError("invalid span")
    return boundaries[offset], boundaries[offset + length]


def _match_rule(match: dict[str, Any]) -> dict[str, Any]:
    rule = match["rule"]
    if (not isinstance(rule, dict) or not isinstance(rule.get("id"), str) or not rule["id"]
            or not isinstance(rule.get("category"), dict)
            or not isinstance(rule["category"].get("id"), str)
            or not isinstance(match.get("message"), str)
            or not isinstance(match.get("replacements"), list)):
        raise ValueError("invalid rule")
    return rule


def _replacement_values(replacements: list[Any]) -> list[str]:
    suggestions: list[str] = []
    for replacement in replacements:
        if not isinstance(replacement, dict) or not isinstance(replacement.get("value"), str):
            raise ValueError("invalid replacement")
        value = replacement["value"]
        if value not in suggestions:
            suggestions.append(value)
    return suggestions


def _match_issue(
    match: Any, text: str, boundaries: dict[int, int], disabled: frozenset[str], version: int,
) -> WritingIssue | None:
    """Validate the whole match first: a disabled rule never hides a malformed one."""
    if not isinstance(match, dict):
        raise ValueError("invalid match")
    start, end = _match_span(match, boundaries)
    rule = _match_rule(match)
    suggestions = _replacement_values(match["replacements"])
    if rule["id"] in disabled:
        return None
    explanation = match.get("shortMessage") or rule.get("description") or match["message"]
    if not isinstance(explanation, str):
        raise ValueError("invalid explanation")
    return WritingIssue(
        issue_id="", rule_id=rule["id"], category=_category(rule),
        start=start, end=end, original=text[start:end], message=match["message"],
        explanation=explanation, suggestions=tuple(suggestions[:5]), severity="warning",
        provider="languagetool", text_version=version,
    )


def _issues(payload: Any, text: str, disabled: frozenset[str], version: int) -> tuple[WritingIssue, ...]:
    """Treat a malformed response as unavailable, never a partial success."""
    if not _valid_envelope(payload):
        raise ValueError("invalid response envelope")
    # Java offsets count UTF-16 units. Only complete scalar boundaries can be
    # selected: neither half of an emoji is a valid Python span boundary.
    boundaries = _utf16_boundaries(text)
    issues = []
    for match in payload["matches"]:
        issue = _match_issue(match, text, boundaries, disabled, version)
        if issue is not None:
            issues.append(issue)
    return tuple(issues)


class LanguageToolLocalAdapter:
    """Use a managed sidecar by default; an explicit URL is an HTTP test seam.

    One injected session belongs to this adapter. Environment proxies/netrc and
    existing session proxies are disabled; redirects never carry text elsewhere.
    The process manager exclusively owns retry and session fallback policy.
    """

    def __init__(
        self, base_url: str | None = None, *, process: "LanguageToolProcess | None" = None,
        session: requests.Session | None = None, timeout: float = 2.0,
    ) -> None:
        if base_url is not None and process is not None:
            raise ValueError("choose a process or an explicit loopback URL")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self._url = _local_url(base_url) if base_url is not None else None
        if self._url is None and process is None:
            from .languagetool_process import LanguageToolProcess
            process = LanguageToolProcess()
        self._process = process
        self._session = session if session is not None else requests.Session()
        self._session.trust_env = False
        self._session.proxies.clear()
        if self._process is not None:
            self._session.mount("http://", _owned_transport(self._process.owns_listener))
        self._timeout = timeout

    def _check_url(self, url: str, text: str, disabled: frozenset[str], version: int) -> tuple[WritingIssue, ...]:
        data = {"text": text, "language": "pt-BR"}
        if disabled:
            data["disabledRules"] = ",".join(sorted(disabled))
        try:
            response = self._session.post(
                _local_url(url) + "/v2/check", data=data, timeout=self._timeout,
                allow_redirects=False, proxies={"http": "", "https": ""},
            )
            with response:
                if response.status_code != 200:
                    raise LanguageToolUnavailable("Concordância indisponível: falha HTTP local.")
                return _issues(response.json(), text, disabled, version)
        except LanguageToolUnavailable:
            raise
        except requests.RequestException:
            raise LanguageToolUnavailable("Concordância indisponível: falha na conexão local.") from None
        except (ValueError, KeyError, TypeError, IndexError):
            raise LanguageToolUnavailable("Concordância indisponível: resposta local inválida.") from None

    def check(
        self, text: str, disabled_rule_ids: frozenset[str], *, text_version: int = 0,
    ) -> tuple[WritingIssue, ...]:
        disabled = frozenset(disabled_rule_ids)
        if self._process is not None:
            return self._process.execute(lambda url: self._check_url(url, text, disabled, text_version))
        assert self._url is not None
        return self._check_url(self._url, text, disabled, text_version)

    def analyze(self, request: WritingRequest, protected: ProtectedText) -> tuple[WritingIssue, ...]:
        return tuple(issue for issue in self.check(
            protected.projected_text, request.disabled_rule_ids, text_version=request.text_version,
        ) if not (_artificial_sentence_start(issue, protected)
                  or _terminal_editorial_ellipsis(issue, protected)))

    def status(self) -> AssistantStatus:
        return self._process.status() if self._process is not None else AssistantStatus("ready", "full")

    def shutdown(self) -> None:
        if self._process is not None:
            self._process.shutdown()
        self._session.close()
