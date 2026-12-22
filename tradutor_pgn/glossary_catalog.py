"""Authoritative glossary records and SQLite catalog V2."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
import hashlib
import os
from pathlib import Path
import sqlite3
import shutil
import tempfile
import threading
import time
from typing import Callable, Literal, Sequence
from uuid import UUID, uuid4

from .app_config import LANGUAGE_NAMES

from .glossary_types import (
    GLOSSARY_PRIORITY_DEFAULT,
    GLOSSARY_RULE_CLEANUP,
    GLOSSARY_RULE_SUGGESTION,
    GLOSSARY_SCOPE_ALL,
    _rule_type_alias,
    _normalize_rule_type,
    normalize_glossary_priority,
    normalize_glossary_scope,
    normalize_glossary_text,
)


@dataclass(frozen=True)
class GlossaryEntry:
    """An immutable catalog record; stable_id survives edits and reordering."""

    stable_id: str
    original_text: str
    replacement_text: str
    rule_type: str = GLOSSARY_RULE_SUGGESTION
    scope: str = GLOSSARY_SCOPE_ALL
    priority: int = GLOSSARY_PRIORITY_DEFAULT
    position: int = 0
    revision: int = 1
    created_at: str = ""
    updated_at: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.revision, bool) or not isinstance(self.revision, int) or self.revision < 1:
            raise ValueError("Entry revision must be a positive integer.")
        object.__setattr__(self, "original_text", normalize_glossary_text(self.original_text))
        object.__setattr__(self, "replacement_text", normalize_glossary_text(self.replacement_text))
        object.__setattr__(self, "rule_type", _normalize_rule_type(self.rule_type))
        object.__setattr__(self, "scope", normalize_glossary_scope(self.scope))
        object.__setattr__(self, "priority", normalize_glossary_priority(self.priority))


@dataclass(frozen=True)
class CatalogSnapshot:
    """One immutable read of the entries and their catalog revision."""

    entries: tuple[GlossaryEntry, ...]
    catalog_revision: int
    default_scope: str = GLOSSARY_SCOPE_ALL

    def __post_init__(self) -> None:
        object.__setattr__(self, "entries", tuple(self.entries))


@dataclass(frozen=True)
class MutationResult:
    """Committed state, with an optional changed entry and mirror warning."""

    snapshot: CatalogSnapshot
    entry: GlossaryEntry | None = None
    mirror_pending: bool = False
    warning: str | None = None


@dataclass(frozen=True)
class ExportResult:
    path: str
    catalog_revision: int
    mirror_pending: bool = False
    warning: str | None = None


@dataclass(frozen=True)
class MirrorResolutionResult:
    backup_path: str
    mirror_pending: bool
    warning: str | None = None


@dataclass(frozen=True)
class ImportReference:
    entry: GlossaryEntry
    origin: Literal["catalog", "import"]
    line_number: int | None = None


@dataclass(frozen=True)
class ImportRow:
    line_number: int
    status: Literal["new", "duplicate", "conflict", "invalid"]
    source: tuple
    entry: GlossaryEntry | None = None
    message: str = ""
    references: tuple[ImportReference, ...] = ()
    references_omitted: int = 0


@dataclass(frozen=True)
class ImportPreview:
    rows: tuple[ImportRow, ...]
    catalog_revision: int


@dataclass(frozen=True)
class ImportResult:
    snapshot: CatalogSnapshot
    preview: ImportPreview
    inserted_count: int
    mirror_pending: bool = False
    warning: str | None = None


@dataclass(frozen=True)
class BackupResult:
    path: str
    catalog_revision: int


@dataclass(frozen=True)
class BackupInspection:
    snapshot: CatalogSnapshot
    fingerprint: str


@dataclass(frozen=True)
class RestorePreview:
    current: CatalogSnapshot
    backup: CatalogSnapshot
    added: tuple[GlossaryEntry, ...]
    removed: tuple[GlossaryEntry, ...]
    changed: tuple[tuple[GlossaryEntry, GlossaryEntry], ...]
    backup_fingerprint: str


@dataclass(frozen=True)
class RestoreResult:
    snapshot: CatalogSnapshot
    mirror_pending: bool = False
    warning: str | None = None


@dataclass(frozen=True)
class GlossaryEntryDraft:
    original_text: str
    replacement_text: str
    rule_type: str = GLOSSARY_RULE_SUGGESTION
    scope: str = GLOSSARY_SCOPE_ALL
    priority: int = GLOSSARY_PRIORITY_DEFAULT


@dataclass(frozen=True)
class GlossaryEntryChanges:
    original_text: str | None = None
    replacement_text: str | None = None
    rule_type: str | None = None
    scope: str | None = None
    priority: int | None = None


LegacyGlossaryEntry = tuple[str, str, str, int, str]


@dataclass(frozen=True)
class MigrationDuplicate:
    first_position: int
    duplicate_position: int
    identity: tuple[str, str, str, str]


@dataclass(frozen=True)
class MigrationReport:
    migrated: bool
    imported_count: int
    duplicates: tuple[MigrationDuplicate, ...] = ()
    backup_paths: tuple[str, ...] = ()
    mirror_pending: bool = False
    warning: str | None = None


class GlossaryConflictError(Exception):
    """An entry or catalog changed since the caller obtained its snapshot."""

    def __init__(
        self,
        stable_id: str | None,
        expected_revision: int,
        current_revision: int | None,
        current_entry: GlossaryEntry | None = None,
    ) -> None:
        self.stable_id = stable_id
        self.expected_revision = expected_revision
        self.current_revision = current_revision
        self.current_entry = current_entry
        super().__init__(
            f"Glossary revision conflict for {stable_id or 'catalog'}: "
            f"expected {expected_revision}, current {current_revision}."
        )


class GlossaryDuplicateError(Exception):
    """The complete canonical identity is already present in the catalog."""


def canonical_identity(entry: GlossaryEntry | tuple) -> tuple[str, str, str, str]:
    """Full identity, also accepting legacy (text, text, phase, priority, scope)."""
    if isinstance(entry, GlossaryEntry):
        original, replacement, phase, scope = (
            entry.original_text, entry.replacement_text, entry.rule_type, entry.scope
        )
    else:
        original, replacement = entry[:2]
        phase = entry[2] if len(entry) >= 3 else GLOSSARY_RULE_SUGGESTION
        scope = entry[4] if len(entry) >= 5 else GLOSSARY_SCOPE_ALL
    return (
        normalize_glossary_text(original),
        normalize_glossary_text(replacement),
        _normalize_rule_type(phase),
        normalize_glossary_scope(scope),
    )


def _is_stored_scope(scope: str, known: set) -> bool:
    """A stored scope is already canonical and names at most two known codes."""
    codes = scope.split(">") if scope else []
    return scope == normalize_glossary_scope(scope) and len(codes) <= 2 and all(
        not code or code in known for code in codes
    )


def _require_stored_phases_and_scopes(rows: Sequence) -> None:
    """Rows are (original, replacement, phase, scope, ...) as read from the table."""
    known = set(LANGUAGE_NAMES)
    for row in rows:
        if _rule_type_alias(row[2]) != row[2]:
            raise ValueError("Migrated glossary contains an invalid rule type.")
        if not _is_stored_scope(row[3], known):
            raise ValueError("Migrated glossary contains an invalid scope.")


def _validated_scope(value) -> str:
    scope = normalize_glossary_scope(value)
    codes = scope.split(">") if scope else []
    if len(codes) > 2 or any(code and code not in LANGUAGE_NAMES for code in codes):
        raise ValueError(f"Idioma de escopo desconhecido: {scope!r}.")
    return scope


def _validated_phase(phase) -> str:
    if phase is not None and (not isinstance(phase, str) or
                              (phase.strip() and _rule_type_alias(phase) is None)):
        raise ValueError(f"Fase de regra desconhecida: {phase!r}.")
    return _normalize_rule_type(phase)


def _validated_priority(priority) -> int:
    if priority is None or priority == "":
        priority = GLOSSARY_PRIORITY_DEFAULT
    if isinstance(priority, bool) or not isinstance(priority, (int, str)):
        raise ValueError("Prioridade precisa ser um número inteiro.")
    try:
        priority = int(priority)
    except (ValueError, OverflowError) as exc:
        raise ValueError("Prioridade precisa ser um número inteiro.") from exc
    if not -(2**63) <= priority < 2**63:
        raise ValueError("Prioridade fora do intervalo inteiro de 64 bits.")
    return priority


def validate_entry_draft(draft: GlossaryEntryDraft) -> GlossaryEntryDraft:
    """Validate raw ingress before permissive legacy normalization loses data.

    All writes and backup validation share this persistible domain. Empty
    cleanup replacements, phase aliases and omitted legacy defaults remain valid.
    """
    if not isinstance(draft.original_text, str) or not isinstance(draft.replacement_text, str):
        raise ValueError("Original e substituição precisam ser textos.")
    original = normalize_glossary_text(draft.original_text)
    replacement = normalize_glossary_text(draft.replacement_text)
    phase = _validated_phase(draft.rule_type)
    if not original:
        raise ValueError("Texto original vazio.")
    if not replacement and phase != GLOSSARY_RULE_CLEANUP:
        raise ValueError("Texto de substituição vazio.")
    scope = _validated_scope(draft.scope)
    priority = _validated_priority(draft.priority)
    return GlossaryEntryDraft(original, replacement, phase, scope, priority)


_BULK_FIELDS = ("rule_type", "scope", "priority")


def _bulk_fields(entry) -> tuple:
    return (entry.rule_type, entry.scope, entry.priority)


def _require_bulk_request(ids: tuple, changes: GlossaryEntryChanges) -> None:
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("Seleção vazia ou com IDs repetidos.")
    if changes.original_text is not None or changes.replacement_text is not None:
        raise ValueError("O lote só permite alterar tipo, escopo e prioridade.")
    if all(getattr(changes, name) is None for name in _BULK_FIELDS):
        raise ValueError("Nenhuma alteração informada.")


def _bulk_candidate(old: GlossaryEntry, changes: GlossaryEntryChanges) -> GlossaryEntryDraft:
    values = {name: getattr(changes, name) if getattr(changes, name) is not None
              else getattr(old, name) for name in _BULK_FIELDS}
    candidate = validate_entry_draft(GlossaryEntryDraft(
        old.original_text, old.replacement_text, **values))
    if (old.rule_type == "automatic" or candidate.rule_type == "automatic") and (
            _bulk_fields(old) != _bulk_fields(candidate)):
        raise ValueError("Regra automática exige análise individual de impacto.")
    return candidate


def _catalog_import_index(snapshot: CatalogSnapshot) -> tuple[set, dict, dict, dict]:
    """Identities, replacements per (original, phase, scope) and catalog references."""
    identities = {canonical_identity(entry) for entry in snapshot.entries}
    replacements: dict = {}
    by_group: dict = {}
    by_identity: dict = {}
    for entry in snapshot.entries:
        original, replacement, phase, scope = canonical_identity(entry)
        reference = ImportReference(entry, "catalog")
        by_group.setdefault((original, phase, scope), []).append(reference)
        by_identity.setdefault((original, replacement, phase, scope), []).append(reference)
    for original, replacement, phase, scope in identities:
        replacements.setdefault((original, phase, scope), set()).add(replacement)
    return identities, replacements, by_group, by_identity


_RESTORE_COMPARED_FIELDS = ("original_text", "replacement_text", "rule_type", "scope", "priority", "position")


def _entries_by_id(snapshot: CatalogSnapshot) -> dict[str, GlossaryEntry]:
    return {entry.stable_id: entry for entry in snapshot.entries}


def _entry_differs(entry: GlossaryEntry, other: GlossaryEntry) -> bool:
    return any(getattr(entry, field) != getattr(other, field) for field in _RESTORE_COMPARED_FIELDS)


def _restore_differences(current: CatalogSnapshot, backup: CatalogSnapshot) -> tuple[tuple, tuple, tuple]:
    """Added, removed and changed (current, backup) entries, matched by stable_id."""
    current_by_id = _entries_by_id(current)
    backup_by_id = _entries_by_id(backup)
    added = tuple(entry for entry in backup.entries if entry.stable_id not in current_by_id)
    removed = tuple(entry for entry in current.entries if entry.stable_id not in backup_by_id)
    changed = tuple((entry, backup_by_id[entry.stable_id]) for entry in current.entries
                    if entry.stable_id in backup_by_id and _entry_differs(entry, backup_by_id[entry.stable_id]))
    return added, removed, changed


def _restored_revision(snapshot: CatalogSnapshot, backup_snapshot: CatalogSnapshot) -> int:
    """One past every catalog and entry revision either side has ever handed out."""
    return max(
        snapshot.catalog_revision, backup_snapshot.catalog_revision,
        *(entry.revision for entry in snapshot.entries),
        *(entry.revision for entry in backup_snapshot.entries),
    ) + 1


def _remove_stage_files(stage: Path, suffixes: tuple[str, ...]) -> None:
    for suffix in suffixes:
        Path(str(stage) + suffix).unlink(missing_ok=True)


def _require_unique_identities(entries: Sequence[GlossaryEntry], candidates: dict) -> None:
    identities = set()
    for entry in entries:
        candidate = candidates.get(entry.stable_id, entry)
        identity = (candidate.original_text, candidate.replacement_text,
                    candidate.rule_type, candidate.scope)
        if identity in identities:
            raise GlossaryDuplicateError(identity)
        identities.add(identity)


CATALOG_SCHEMA_VERSION = 1
CATALOG_BUSY_TIMEOUT_MS = 5000
_ENTRY_SCHEMA = """
    CREATE TABLE IF NOT EXISTS glossary_entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        stable_id TEXT NOT NULL UNIQUE,
        revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
        original_text TEXT NOT NULL,
        replacement_text TEXT NOT NULL,
        rule_type TEXT NOT NULL DEFAULT 'suggestion'
            CHECK (rule_type IN ('suggestion', 'cleanup', 'automatic')),
        priority INTEGER NOT NULL DEFAULT 0,
        scope TEXT NOT NULL DEFAULT '',
        position INTEGER NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
"""
_METADATA_SCHEMA = """
    CREATE TABLE IF NOT EXISTS glossary_metadata (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
"""

_DIVERGENT_MIRROR = "Espelho legado divergente; revisão externa preservada."


def _file_sha256(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


_access_locks: dict[str, threading.RLock] = {}
_access_guard = threading.Lock()
_access_depth = threading.local()


def _lock_first_byte(handle) -> None:
    """Try once to lock the sidecar's first byte; OSError while another holds it."""
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_first_byte(handle) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _ensure_lockable_byte(handle) -> None:
    if os.fstat(handle.fileno()).st_size == 0:
        handle.write(b"\0")
        handle.flush()


def _wait_for_file_lock(handle) -> None:
    deadline = time.monotonic() + CATALOG_BUSY_TIMEOUT_MS / 1000
    while True:
        try:
            _lock_first_byte(handle)
            return
        except OSError as exc:
            if time.monotonic() >= deadline:
                raise sqlite3.OperationalError("Glossary catalog is busy.") from exc
            time.sleep(0.01)


def _thread_access_depths() -> dict[str, int]:
    depths = getattr(_access_depth, "paths", None)
    if depths is None:
        depths = _access_depth.paths = {}
    return depths


@contextmanager
def _catalog_access(db_path: str):
    """Serialize catalog connections and replacement across threads/processes.

    The sidecar is stable across os.replace. SQLite alone cannot protect the
    interval after closing our connections and before replacing the database.
    """
    # db_path was resolved by the catalog constructor. Do not touch the
    # database file before acquiring the lock: Windows path resolution may
    # briefly open a handle which prevents another thread's os.replace.
    key = os.path.normcase(os.path.abspath(db_path))
    with _access_guard:
        lock = _access_locks.setdefault(key, threading.RLock())
    if not lock.acquire(timeout=CATALOG_BUSY_TIMEOUT_MS / 1000):
        raise sqlite3.OperationalError("Glossary catalog is busy.")
    depths = _thread_access_depths()
    depth = depths.get(key, 0)
    handle = None
    locked = False
    try:
        if not depth:
            handle = open(key + ".lock", "a+b")
            _ensure_lockable_byte(handle)
            _wait_for_file_lock(handle)
            locked = True
        depths[key] = depth + 1
        yield
    finally:
        if depth:
            depths[key] = depth
        else:
            depths.pop(key, None)
        if handle is not None:
            try:
                if locked:
                    _unlock_first_byte(handle)
            finally:
                handle.close()
        lock.release()


class _CatalogConnection(sqlite3.Connection):
    """Hold the replacement lock until this owned connection is closed."""

    access = None

    def close(self):
        try:
            super().close()
        finally:
            if self.access is not None:
                access, self.access = self.access, None
                access.__exit__(None, None, None)


class GlossaryCatalog:
    """Own the V2 schema and read entries with their matching global revision.

    Connections are short lived and owned by each operation. Initialization is
    explicit; reads never create a catalog or consult the legacy text/cache.
    """

    def __init__(self, db_path: str, mirror_path: str | None = None):
        self.db_path = str(db_path)
        self._access_key = str(Path(db_path).resolve())
        self.mirror_path = mirror_path

    def _connect(self, *, create: bool = False) -> sqlite3.Connection:
        access = _catalog_access(self._access_key)
        access.__enter__()
        try:
            path = Path(self.db_path).resolve().as_uri()
            conn = sqlite3.connect(
                f"{path}?mode={'rwc' if create else 'rw'}",
                uri=True,
                timeout=CATALOG_BUSY_TIMEOUT_MS / 1000,
                factory=_CatalogConnection,
            )
            conn.access = access
        except BaseException:
            access.__exit__(None, None, None)
            raise
        try:
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout = {CATALOG_BUSY_TIMEOUT_MS}")
        except BaseException:
            conn.close()
            raise
        return conn

    def initialize(self) -> ExportResult | None:
        """Create the V2 schema once, preserving all existing records/revisions."""
        Path(self.db_path).resolve().parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect(create=True)) as conn, conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(_ENTRY_SCHEMA)
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_glossary_canonical_identity
                ON glossary_entries(original_text, replacement_text, rule_type, scope)
                """
            )
            conn.execute(_METADATA_SCHEMA)
            conn.executemany(
                "INSERT OR IGNORE INTO glossary_metadata (key, value) VALUES (?, ?)",
                (("schema_version", str(CATALOG_SCHEMA_VERSION)), ("catalog_revision", "1")),
            )
            self._ensure_default_scope(conn)
        if self.mirror_path is not None and self._migration_completed():
            return self.export_legacy()
        return self.retry_pending_mirror()

    @staticmethod
    def _metadata(conn: sqlite3.Connection, key: str) -> str | None:
        row = conn.execute(
            "SELECT value FROM glossary_metadata WHERE key = ?", (key,)
        ).fetchone()
        return row[0] if row else None

    @staticmethod
    def _set_metadata(conn: sqlite3.Connection, key: str, value: str) -> None:
        conn.execute(
            "INSERT INTO glossary_metadata (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    @staticmethod
    def _scope_inferred_from_entries(conn: sqlite3.Connection) -> str:
        """The language most entries carry, or global when none dominates.

        The migration writes the scope each rule inherits from `escopo = 'pt'`
        on the rule itself, so a catalog whose file declared a language shows it
        on most of its entries even when the metadata lost it.
        """
        total = conn.execute("SELECT COUNT(*) FROM glossary_entries").fetchone()[0]
        row = conn.execute(
            "SELECT scope, COUNT(*) FROM glossary_entries WHERE scope <> ? "
            "GROUP BY scope ORDER BY COUNT(*) DESC LIMIT 1",
            (GLOSSARY_SCOPE_ALL,),
        ).fetchone()
        if row is None or row[1] * 2 <= total:
            return GLOSSARY_SCOPE_ALL
        return _validated_scope(row[0])

    def _ensure_default_scope(self, conn: sqlite3.Connection) -> None:
        """Give the catalog its default scope, and repair one lost to the fallback.

        The verified canonical mirror says it best. Without it (edited, missing),
        the entries say it: falling back to global, as this did until 2026-12-03,
        dropped the `escopo = 'pt'` header from every export and made each rule
        added afterwards apply to all seven languages (98 rules on the
        development catalog). A global default over a catalog whose rules are
        mostly one language is that same loss, and is repaired the same way;
        no stored rule changes scope — only the header and new rules do.
        """
        stored = self._metadata(conn, "default_scope")
        if stored is not None:
            if stored == GLOSSARY_SCOPE_ALL:
                inferred = self._scope_inferred_from_entries(conn)
                if inferred != GLOSSARY_SCOPE_ALL:
                    self._set_metadata(conn, "default_scope", inferred)
            return
        scope = None
        if self.mirror_path is not None:
            try:
                contents = Path(self.mirror_path).read_bytes()
                if hashlib.sha256(contents).hexdigest() == self._metadata(conn, "legacy_mirror_hash"):
                    from .glossario import _read_default_scope

                    scope = _validated_scope(_read_default_scope(contents.decode("utf-8"), self.mirror_path))
            except (OSError, UnicodeError, SyntaxError, ValueError):
                pass
        if scope is None:
            scope = self._scope_inferred_from_entries(conn)
        self._set_metadata(conn, "default_scope", scope)

    def _legacy_export_target(self, path: str | None) -> Path:
        target = Path(path or self.mirror_path or "")
        if not str(target) or target == Path("."):
            raise ValueError("Legacy mirror path is required.")
        # Read, compare and replace the same file.  In particular, following a
        # symlink only for comparison and then replacing the link itself would
        # leave the mirror stale while recording the new contents' hash.
        return self._require_separate_file(str(target), allow_mirror=True)

    def _pending_mirror_export(
        self, conn: sqlite3.Connection, target: Path, snapshot: CatalogSnapshot,
        warning: str, canonical: bool,
    ) -> ExportResult:
        if canonical:
            self._set_metadata(conn, "mirror_pending", "1")
            self._set_metadata(conn, "mirror_error", warning)
        return ExportResult(str(target), snapshot.catalog_revision, True, warning)

    def _publish_legacy(
        self, conn: sqlite3.Connection, target: Path, snapshot: CatalogSnapshot,
        actual_hash: str | None, canonical: bool,
    ) -> ExportResult:
        # Import is local to keep the catalog independent of the legacy parser.
        from .glossario import _serialize_entries

        entries = [
            (e.original_text, e.replacement_text, e.rule_type, e.priority, e.scope)
            for e in snapshot.entries
        ]
        contents = _serialize_entries(entries, default_scope=snapshot.default_scope).encode("utf-8")
        publication_hash = hashlib.sha256(contents).hexdigest()
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=target.parent, prefix=f".{target.name}.",
                delete=False,
            ) as stage:
                temporary = Path(stage.name)
                stage.write(contents)
                stage.flush()
                os.fsync(stage.fileno())
            # Detect an edit made while preparing the temporary file.
            if _file_sha256(target) != actual_hash:
                return self._pending_mirror_export(conn, target, snapshot, _DIVERGENT_MIRROR, canonical)
            if canonical:
                self._set_metadata(conn, "mirror_publish_hash", publication_hash)
                self._set_metadata(conn, "mirror_pending", "1")
                # Keep the stable catalog lock across this commit and
                # replacement. A crash after replace can then recognize
                # the exact bytes we intended to publish.
                conn.commit()
                conn.execute("BEGIN IMMEDIATE")
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        if canonical:
            self._set_metadata(conn, "legacy_mirror_hash", publication_hash)
            conn.execute("DELETE FROM glossary_metadata WHERE key = 'mirror_publish_hash'")
            self._set_metadata(conn, "mirror_pending", "0")
            self._set_metadata(conn, "mirror_error", "")
        return ExportResult(str(target), snapshot.catalog_revision)

    def export_legacy(self, path: str | None = None) -> ExportResult:
        """Publish the newest committed snapshot without replacing external edits."""
        target = self._legacy_export_target(path)
        canonical = self.mirror_path is not None and target.resolve() == Path(self.mirror_path).resolve()
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if canonical:
                self._ensure_default_scope(conn)
            snapshot = self._snapshot(conn)
            known_hash = self._metadata(conn, "legacy_mirror_hash")
            intended_hash = self._metadata(conn, "mirror_publish_hash")
            try:
                actual_hash = _file_sha256(target)
                # A durable intent is evidence of our own interrupted publication,
                # never a license to accept arbitrary external changes.
                if canonical and actual_hash != known_hash and actual_hash != intended_hash:
                    return self._pending_mirror_export(conn, target, snapshot, _DIVERGENT_MIRROR, canonical)
                return self._publish_legacy(conn, target, snapshot, actual_hash, canonical)
            except OSError as exc:
                warning = f"Espelho legado pendente ({type(exc).__name__})."
                return self._pending_mirror_export(conn, target, snapshot, warning, canonical)

    def accept_external_mirror(
        self, expected_hash: str, expected_catalog_revision: int,
    ) -> MirrorResolutionResult:
        """After explicit review, back up exact external bytes and republish.

        The digest ties consent to the reviewed bytes. An intervening edit is
        never accepted; export_legacy repeats the check immediately before replace.
        """
        if self.mirror_path is None:
            raise ValueError("Legacy mirror path is required.")
        target = self._require_separate_file(self.mirror_path, allow_mirror=True)
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_catalog_revision(conn, expected_catalog_revision)
            external = target.read_bytes()
            if hashlib.sha256(external).hexdigest() != expected_hash:
                raise ValueError("O arquivo mudou após a revisão; revise novamente.")
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=target.parent, prefix=f"{target.name}.revisao-",
                suffix=".bak", delete=False,
            ) as backup:
                backup.write(external)
                backup.flush()
                os.fsync(backup.fileno())
                backup_path = backup.name
            self._set_metadata(conn, "legacy_mirror_hash", expected_hash)
            self._set_metadata(conn, "mirror_pending", "1")
        result = self.export_legacy()
        return MirrorResolutionResult(backup_path, result.mirror_pending, result.warning)

    def retry_pending_mirror(self) -> ExportResult | None:
        if self.mirror_path is None:
            return None
        with closing(self._connect()) as conn:
            pending = self._metadata(conn, "mirror_pending")
        return self.export_legacy() if pending == "1" else None

    def _committed_result(
        self, snapshot: CatalogSnapshot, entry: GlossaryEntry | None = None,
    ) -> MutationResult:
        if self.mirror_path is None:
            return MutationResult(snapshot, entry)
        try:
            mirror = self.export_legacy()
        except (sqlite3.Error, OSError) as exc:
            warning = f"Espelho legado pendente ({type(exc).__name__})."
            try:
                with closing(self._connect()) as conn, conn:
                    conn.execute("BEGIN IMMEDIATE")
                    self._set_metadata(conn, "mirror_pending", "1")
                    self._set_metadata(conn, "mirror_error", warning)
            except (sqlite3.Error, OSError):
                # The mutation already committed mirror_pending with its data.
                # A lock must not turn that success into an apparent failure.
                pass
            return MutationResult(snapshot, entry, True, warning)
        return MutationResult(snapshot, entry, mirror.mirror_pending, mirror.warning)

    def list_entries(self) -> CatalogSnapshot:
        """Read a coherent snapshot ordered by the stored presentation position."""
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN")
            return self._snapshot(conn)

    @staticmethod
    def _snapshot(conn: sqlite3.Connection) -> CatalogSnapshot:
        row = conn.execute(
            "SELECT value FROM glossary_metadata WHERE key = 'catalog_revision'"
        ).fetchone()
        if row is None:
            raise ValueError("Glossary catalog has no catalog_revision.")
        rows = conn.execute(
            """
            SELECT stable_id, original_text, replacement_text, rule_type, scope,
                   priority, position, revision, created_at, updated_at
            FROM glossary_entries ORDER BY position, id
            """
        ).fetchall()
        return CatalogSnapshot(
            entries=tuple(GlossaryEntry(**dict(entry)) for entry in rows),
            catalog_revision=int(row[0]),
            default_scope=GlossaryCatalog._metadata(conn, "default_scope") or GLOSSARY_SCOPE_ALL,
        )

    @staticmethod
    def _preview_import(entries: Sequence[LegacyGlossaryEntry], snapshot: CatalogSnapshot) -> ImportPreview:
        identities, replacements, by_group, by_identity = _catalog_import_index(snapshot)
        rows = []
        for line_number, raw in enumerate(entries, 1):
            source = tuple(raw) if isinstance(raw, (tuple, list)) else (raw,)
            try:
                prepared, _ = GlossaryCatalog._prepare_legacy([raw])
                entry = prepared[0]
            except (ValueError, TypeError, IndexError) as exc:
                rows.append(ImportRow(line_number, "invalid", source, message=str(exc)))
                continue
            identity = canonical_identity(entry)
            original, replacement, phase, scope = identity
            group = (original, phase, scope)
            if identity in identities:
                status = "duplicate"
                references = by_identity.get(identity, [])
            elif group in replacements and replacement not in replacements[group]:
                status = "conflict"
                references = by_group.get(group, [])
            else:
                status = "new"
                references = []
                identities.add(identity)
                replacements.setdefault(group, set()).add(replacement)
                reference = ImportReference(entry, "import", line_number)
                by_group.setdefault(group, []).append(reference)
                by_identity.setdefault(identity, []).append(reference)
            rows.append(ImportRow(line_number, status, source, entry,
                                  references=tuple(references[:10]), references_omitted=max(0, len(references) - 10)))
        return ImportPreview(tuple(rows), snapshot.catalog_revision)

    def preview_import(self, entries: Sequence[LegacyGlossaryEntry]) -> ImportPreview:
        """Classify every source row without changing the catalog."""
        return self._preview_import(entries, self.list_entries())

    def import_entries(
        self, entries: Sequence[LegacyGlossaryEntry], mode: Literal["append"],
        expected_catalog_revision: int,
    ) -> ImportResult:
        """Append only new identities in one transaction matching the preview."""
        if mode != "append":
            raise ValueError("Only append import is supported.")
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_catalog_revision(conn, expected_catalog_revision)
            snapshot = self._snapshot(conn)
            preview = self._preview_import(entries, snapshot)
            accepted = [row.entry for row in preview.rows if row.status == "new"]
            for offset, entry in enumerate(accepted, len(snapshot.entries)):
                self._insert_legacy_entry(conn, GlossaryEntry(
                    stable_id=entry.stable_id, original_text=entry.original_text,
                    replacement_text=entry.replacement_text, rule_type=entry.rule_type,
                    priority=entry.priority, scope=entry.scope, position=offset,
                ))
            if accepted:
                self._increment_catalog_revision(conn)
            snapshot = self._snapshot(conn)
        result = self._committed_result(snapshot) if accepted else MutationResult(snapshot)
        return ImportResult(snapshot, preview, len(accepted), result.mirror_pending, result.warning)

    @staticmethod
    def _same_existing_file(target: Path, source: Path) -> bool:
        """Whether both exist and are one file. SQLite may delete a sidecar at any
        moment, so asking `exists()` first would only leave a gap to fail in."""
        try:
            return target.samefile(source)
        except OSError:
            return False

    def _require_separate_file(self, path: str, *, allow_mirror: bool = False) -> Path:
        target = Path(path).resolve()
        protected = [Path(self.db_path + suffix).resolve() for suffix in ("", "-wal", "-shm", ".lock")]
        if self.mirror_path is not None and not allow_mirror:
            protected.append(Path(self.mirror_path).resolve())
        for source in protected:
            if target == source or self._same_existing_file(target, source):
                raise ValueError("Destination must be separate from the catalog and its mirror/sidecars.")
        return target

    @staticmethod
    def _copy_database(source: str, target: Path) -> None:
        with closing(sqlite3.connect(Path(source).resolve().as_uri() + "?mode=ro", uri=True)) as original:
            with closing(sqlite3.connect(target)) as copied:
                original.backup(copied)

    @staticmethod
    def _require_backup_schema(conn: sqlite3.Connection) -> None:
        # `_` is a wildcard in LIKE.  A predicate such as `NOT LIKE
        # 'sqlite_%'` therefore hides attacker-controlled names like
        # `sqliteErase`; only SQLite's literal reserved prefix is exempt.
        objects = conn.execute(
            "SELECT type, name FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'"
        ).fetchall()
        if {tuple(row) for row in objects} != {
            ("table", "glossary_entries"), ("table", "glossary_metadata"),
            ("index", "idx_glossary_canonical_identity"),
        }:
            raise ValueError("Incompatible glossary backup schema objects.")

        def normalize_schema(sql):
            return " ".join(sql.split()).replace("CREATE TABLE IF NOT EXISTS", "CREATE TABLE")

        for name, expected in (("glossary_entries", _ENTRY_SCHEMA), ("glossary_metadata", _METADATA_SCHEMA)):
            sql = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()[0]
            if normalize_schema(sql) != normalize_schema(expected):
                raise ValueError("Incompatible glossary backup table schema or constraints.")

    @staticmethod
    def _unique_entry_indexes(conn: sqlite3.Connection) -> tuple[dict, dict]:
        """Fields and (field, collation, descending) of each plain unique index."""
        indexes = {}
        index_semantics = {}
        for index in conn.execute("PRAGMA index_list(glossary_entries)"):
            # The name is database data; quote it as an SQL string literal.
            quoted = index[1].replace("'", "''")
            fields = tuple(row[2] for row in conn.execute(f"PRAGMA index_info('{quoted}')"))
            if index[2] and not index[4]:
                indexes[index[1]] = fields
                index_semantics[index[1]] = tuple(
                    (row[2], row[4], row[3])
                    for row in conn.execute(f"PRAGMA index_xinfo('{quoted}')")
                    if row[5]
                )
        return indexes, index_semantics

    @staticmethod
    def _require_backup_indexes(conn: sqlite3.Connection) -> None:
        indexes, index_semantics = GlossaryCatalog._unique_entry_indexes(conn)
        if indexes.get("idx_glossary_canonical_identity") != (
            "original_text", "replacement_text", "rule_type", "scope"
        ) or index_semantics.get("idx_glossary_canonical_identity") != (
            ("original_text", "BINARY", 0),
            ("replacement_text", "BINARY", 0),
            ("rule_type", "BINARY", 0),
            ("scope", "BINARY", 0),
        ) or ("stable_id",) not in indexes.values():
            raise ValueError("Incompatible glossary backup identity indexes.")

    @staticmethod
    def _require_backup_entries(conn: sqlite3.Connection, snapshot: CatalogSnapshot) -> None:
        raw_rows = conn.execute("SELECT * FROM glossary_entries ORDER BY position, id").fetchall()
        for raw, entry in zip(raw_rows, snapshot.entries):
            UUID(entry.stable_id)
            validate_entry_draft(GlossaryEntryDraft(
                raw["original_text"], raw["replacement_text"], raw["rule_type"], raw["scope"], raw["priority"],
            ))
            if any(raw[field] != getattr(entry, field) for field in (
                "original_text", "replacement_text", "rule_type", "scope", "priority",
            )) or not isinstance(raw["revision"], int) or not isinstance(raw["priority"], int):
                raise ValueError("Invalid glossary backup entry values.")

    @staticmethod
    def _validate_backup(conn: sqlite3.Connection) -> CatalogSnapshot:
        if [row[0] for row in conn.execute("PRAGMA integrity_check")] != ["ok"]:
            raise ValueError("Glossary backup failed SQLite integrity check.")
        GlossaryCatalog._require_backup_schema(conn)
        GlossaryCatalog._require_backup_indexes(conn)
        if GlossaryCatalog._metadata(conn, "schema_version") != str(CATALOG_SCHEMA_VERSION):
            raise ValueError("Incompatible glossary backup version.")
        snapshot = GlossaryCatalog._snapshot(conn)
        if snapshot.catalog_revision < 1:
            raise ValueError("Invalid glossary backup catalog revision.")
        GlossaryCatalog._validate_migration(conn, len(snapshot.entries))
        GlossaryCatalog._require_backup_entries(conn, snapshot)
        scope = snapshot.default_scope
        if scope != _validated_scope(scope):
            raise ValueError("Invalid glossary backup default scope.")
        return snapshot

    def backup(self, destination: str) -> BackupResult:
        """Publish a consistent SQLite backup, including committed WAL data."""
        target = self._require_separate_file(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=f".{target.name}.backup-", delete=False) as temp:
            stage = Path(temp.name)
        try:
            with closing(self._connect()) as source:
                with closing(sqlite3.connect(stage)) as copied:
                    source.backup(copied)
                    copied.row_factory = sqlite3.Row
                    snapshot = self._validate_backup(copied)
                    copied.execute("PRAGMA journal_mode = DELETE")
            with stage.open("r+b") as contents:
                os.fsync(contents.fileno())
            os.replace(stage, target)
            return BackupResult(str(target), snapshot.catalog_revision)
        finally:
            for suffix in ("", "-wal", "-shm", "-journal"):
                Path(str(stage) + suffix).unlink(missing_ok=True)

    @staticmethod
    def _restore_fingerprint(conn: sqlite3.Connection) -> str:
        """Assina o conteúdo lógico validado, incluindo esquema e metadados."""
        digest = hashlib.sha256()
        queries = (
            ("schema", "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"),
            ("entries", "SELECT * FROM glossary_entries ORDER BY id"),
            ("metadata", "SELECT * FROM glossary_metadata ORDER BY key COLLATE BINARY"),
            ("sequence", "SELECT name, seq FROM sqlite_sequence ORDER BY name"),
        )
        for name, query in queries:
            digest.update(name.encode("ascii") + b"\0")
            for row in conn.execute(query):
                # repr preserva o tipo SQLite e todo o texto, inclusive NUL;
                # quote()/iterdump() do SQLite trunca cadeias nesse caractere.
                encoded = repr(tuple(row)).encode("utf-8")
                digest.update(len(encoded).to_bytes(8, "big"))
                digest.update(encoded)
        return digest.hexdigest()

    def inspect_backup(self, backup_path: str) -> BackupInspection:
        """Valida uma cópia consistente e calcula a impressão do conteúdo lógico."""
        source = self._require_separate_file(backup_path)
        with tempfile.TemporaryDirectory(prefix="pgn-glossary-inspect-") as directory:
            stage = Path(directory) / "backup.db"
            self._copy_database(str(source), stage)
            with closing(sqlite3.connect(stage)) as conn:
                conn.row_factory = sqlite3.Row
                snapshot = self._validate_backup(conn)
                return BackupInspection(snapshot, self._restore_fingerprint(conn))

    def preview_restore(self, backup_path: str) -> RestorePreview:
        """Compara uma cópia consistente do backup sem modificar o catálogo."""
        source = self._require_separate_file(backup_path)
        with tempfile.TemporaryDirectory(prefix="pgn-glossary-preview-") as directory:
            stage = Path(directory) / "backup.db"
            self._copy_database(str(source), stage)
            with closing(sqlite3.connect(stage)) as conn:
                conn.row_factory = sqlite3.Row
                backup = self._validate_backup(conn)
                fingerprint = self._restore_fingerprint(conn)
        current = self.list_entries()
        added, removed, changed = _restore_differences(current, backup)
        return RestorePreview(current, backup, added, removed, changed, fingerprint)

    def restore(self, backup_path: str, expected_catalog_revision: int, *,
                expected_backup_fingerprint: str | None = None) -> RestoreResult:
        """Validate a staged backup, then replace after CAS with no open owned handles."""
        source = self._require_separate_file(backup_path)
        target = Path(self.db_path).resolve()
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=f".{target.name}.restore-", delete=False) as temp:
            stage = Path(temp.name)
        try:
            backup_snapshot = self._staged_backup_snapshot(source, stage, expected_backup_fingerprint)
            with _catalog_access(self._access_key):
                if target.stat().st_nlink > 1:
                    raise ValueError("Cannot restore a glossary catalog with hard-link aliases.")
                with closing(self._connect()) as current, current:
                    current.execute("BEGIN IMMEDIATE")
                    self._require_catalog_revision(current, expected_catalog_revision)
                    snapshot = self._snapshot(current)
                    mirror_hash = self._metadata(current, "legacy_mirror_hash")
                revision = _restored_revision(snapshot, backup_snapshot)
                self._stamp_restored_stage(stage, revision, backup_snapshot.default_scope, mirror_hash)
                with closing(sqlite3.connect(stage)) as restored:
                    restored.row_factory = sqlite3.Row
                    # Revalidate after our revision/metadata mutations so a
                    # hostile trigger or schema side effect can never reach
                    # publication merely because the source validated once.
                    staged_snapshot = self._validate_backup(restored)
                    restored.execute("PRAGMA journal_mode = WAL")
                # Checkpoint and leave DELETE mode before closing the last
                # owned connection: no WAL belonging to the old inode survives.
                with closing(self._connect()) as current:
                    checkpoint = current.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                    if checkpoint[0]:
                        raise sqlite3.OperationalError("Glossary catalog has active readers.")
                    current.execute("PRAGMA journal_mode = DELETE")
                try:
                    if target.stat().st_nlink > 1:
                        raise ValueError("Cannot restore a glossary catalog with hard-link aliases.")
                    with stage.open("r+b") as contents:
                        os.fsync(contents.fileno())
                    os.replace(stage, target)
                except BaseException:
                    # Publication failed: keep the original catalog's WAL
                    # behavior as well as its data and revisions.
                    with closing(self._connect()) as current:
                        current.execute("PRAGMA journal_mode = WAL")
                    raise
                # The staged image already carries WAL mode and the result.
                # No post-publication read may turn this success into failure.
                result = self._committed_result(staged_snapshot)
                return RestoreResult(result.snapshot, result.mirror_pending, result.warning)
        finally:
            _remove_stage_files(stage, ("", "-wal", "-shm", "-journal"))

    def _staged_backup_snapshot(
        self, source: Path, stage: Path, expected_fingerprint: str | None,
    ) -> CatalogSnapshot:
        """Copy the backup to the stage, validate it and pin the previewed contents."""
        self._copy_database(str(source), stage)
        with closing(sqlite3.connect(stage)) as restored:
            restored.row_factory = sqlite3.Row
            backup_snapshot = self._validate_backup(restored)
            if (expected_fingerprint is not None and
                    self._restore_fingerprint(restored) != expected_fingerprint):
                raise ValueError("O backup mudou desde a prévia; faça uma nova comparação.")
            restored.execute("PRAGMA journal_mode = DELETE")
        return backup_snapshot

    def _stamp_restored_stage(
        self, stage: Path, revision: int, default_scope: str, mirror_hash: str | None,
    ) -> None:
        with closing(sqlite3.connect(stage)) as restored, restored:
            restored.execute("BEGIN IMMEDIATE")
            self._set_metadata(restored, "catalog_revision", str(revision))
            self._set_metadata(restored, "default_scope", default_scope)
            self._set_metadata(restored, "migration_completed", "1")
            # All old per-entry tokens must fail, including IDs which
            # disappeared after this backup and are now reintroduced.
            restored.execute("UPDATE glossary_entries SET revision = ?", (revision,))
            restored.execute("DELETE FROM glossary_metadata WHERE key='legacy_mirror_hash'")
            if mirror_hash is not None:
                self._set_metadata(restored, "legacy_mirror_hash", mirror_hash)
            self._set_metadata(restored, "mirror_pending", "1" if self.mirror_path else "0")
            self._set_metadata(restored, "mirror_error", "")

    @staticmethod
    def _entry(conn: sqlite3.Connection, stable_id: str) -> GlossaryEntry | None:
        row = conn.execute(
            """SELECT stable_id, original_text, replacement_text, rule_type, scope,
                      priority, position, revision, created_at, updated_at
               FROM glossary_entries WHERE stable_id = ?""", (stable_id,),
        ).fetchone()
        return GlossaryEntry(**dict(row)) if row is not None else None

    @staticmethod
    def _require_catalog_revision(conn: sqlite3.Connection, expected: int) -> None:
        row = conn.execute(
            "SELECT value FROM glossary_metadata WHERE key = 'catalog_revision'"
        ).fetchone()
        current = int(row[0]) if row is not None else None
        if current != expected:
            raise GlossaryConflictError(None, expected, current)

    @staticmethod
    def _require_entry_revision(
        conn: sqlite3.Connection, stable_id: str, expected: int,
    ) -> GlossaryEntry:
        current = GlossaryCatalog._entry(conn, stable_id)
        if current is None or current.revision != expected:
            raise GlossaryConflictError(
                stable_id, expected, current.revision if current else None, current,
            )
        return current

    def _increment_catalog_revision(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            "UPDATE glossary_metadata SET value = CAST(value AS INTEGER) + 1 "
            "WHERE key = 'catalog_revision'"
        )
        if self.mirror_path is not None:
            # Persist recovery before committing, even if export cannot connect.
            self._set_metadata(conn, "mirror_pending", "1")

    @staticmethod
    def _compact_positions(conn: sqlite3.Connection) -> None:
        rows = conn.execute("SELECT id FROM glossary_entries ORDER BY position, id").fetchall()
        conn.executemany(
            "UPDATE glossary_entries SET position = ? WHERE id = ?",
            ((position, row[0]) for position, row in enumerate(rows)),
        )

    def add(self, draft: GlossaryEntryDraft, expected_catalog_revision: int) -> MutationResult:
        """Append a new entry only when the caller's catalog snapshot is current."""
        draft = validate_entry_draft(draft)
        candidate = GlossaryEntry(
            stable_id=str(uuid4()), original_text=draft.original_text,
            replacement_text=draft.replacement_text, rule_type=draft.rule_type,
            scope=draft.scope, priority=draft.priority,
        )
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_catalog_revision(conn, expected_catalog_revision)
            position = conn.execute("SELECT COUNT(*) FROM glossary_entries").fetchone()[0]
            try:
                conn.execute(
                    """INSERT INTO glossary_entries
                       (stable_id, original_text, replacement_text, rule_type,
                        scope, priority, position, revision)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 1)""",
                    (candidate.stable_id, candidate.original_text, candidate.replacement_text,
                     candidate.rule_type, candidate.scope, candidate.priority, position),
                )
            except sqlite3.IntegrityError as exc:
                raise GlossaryDuplicateError(canonical_identity(candidate)) from exc
            self._increment_catalog_revision(conn)
            result = MutationResult(self._snapshot(conn), self._entry(conn, candidate.stable_id))
        return self._committed_result(result.snapshot, result.entry)

    def update(
        self, stable_id: str, expected_revision: int, changes: GlossaryEntryChanges,
    ) -> MutationResult:
        """Edit precisely one matching ID/revision; other entries may change concurrently."""
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            old = self._require_entry_revision(conn, stable_id, expected_revision)
            values = {
                name: getattr(changes, name) if getattr(changes, name) is not None else getattr(old, name)
                for name in ("original_text", "replacement_text", "rule_type", "scope", "priority")
            }
            draft = validate_entry_draft(GlossaryEntryDraft(**values))
            candidate = GlossaryEntry(
                stable_id=stable_id, position=old.position, revision=old.revision,
                created_at=old.created_at, updated_at=old.updated_at,
                original_text=draft.original_text, replacement_text=draft.replacement_text,
                rule_type=draft.rule_type, scope=draft.scope, priority=draft.priority,
            )
            try:
                cursor = conn.execute(
                    """UPDATE glossary_entries SET original_text = ?, replacement_text = ?,
                       rule_type = ?, scope = ?, priority = ?, revision = revision + 1,
                       updated_at = CURRENT_TIMESTAMP
                       WHERE stable_id = ? AND revision = ?""",
                    (candidate.original_text, candidate.replacement_text, candidate.rule_type,
                     candidate.scope, candidate.priority, stable_id, expected_revision),
                )
            except sqlite3.IntegrityError as exc:
                raise GlossaryDuplicateError(canonical_identity(candidate)) from exc
            if cursor.rowcount != 1:
                self._require_entry_revision(conn, stable_id, expected_revision)
                raise GlossaryConflictError(stable_id, expected_revision, None)
            self._increment_catalog_revision(conn)
            result = MutationResult(self._snapshot(conn), self._entry(conn, stable_id))
        return self._committed_result(result.snapshot, result.entry)

    def update_many(
        self, stable_ids: Sequence[str], expected_catalog_revision: int,
        changes: GlossaryEntryChanges,
    ) -> MutationResult:
        """Apply selected metadata changes in one optimistic transaction."""
        ids = tuple(stable_ids)
        _require_bulk_request(ids, changes)
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_catalog_revision(conn, expected_catalog_revision)
            snapshot = self._snapshot(conn)
            entries = {entry.stable_id: entry for entry in snapshot.entries}
            if any(stable_id not in entries for stable_id in ids):
                raise ValueError("Uma regra marcada não existe mais.")
            candidates = {stable_id: _bulk_candidate(entries[stable_id], changes) for stable_id in ids}
            _require_unique_identities(snapshot.entries, candidates)
            changed = False
            for stable_id, draft in candidates.items():
                if _bulk_fields(entries[stable_id]) == _bulk_fields(draft):
                    continue
                conn.execute("""UPDATE glossary_entries SET rule_type = ?, scope = ?, priority = ?,
                                revision = revision + 1, updated_at = CURRENT_TIMESTAMP
                                WHERE stable_id = ?""",
                             (draft.rule_type, draft.scope, draft.priority, stable_id))
                changed = True
            if changed:
                self._increment_catalog_revision(conn)
            result = self._snapshot(conn)
        return self._committed_result(result)

    def delete(self, stable_id: str, expected_revision: int) -> MutationResult:
        """Remove exactly the requested revision and close the position gap."""
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            old = self._require_entry_revision(conn, stable_id, expected_revision)
            cursor = conn.execute(
                "DELETE FROM glossary_entries WHERE stable_id = ? AND revision = ?",
                (stable_id, expected_revision),
            )
            if cursor.rowcount != 1:
                self._require_entry_revision(conn, stable_id, expected_revision)
                raise GlossaryConflictError(stable_id, expected_revision, None)
            self._compact_positions(conn)
            self._increment_catalog_revision(conn)
            result = MutationResult(self._snapshot(conn), old)
        return self._committed_result(result.snapshot, result.entry)

    def delete_many(
        self, stable_ids: Sequence[str], expected_catalog_revision: int,
    ) -> MutationResult:
        """Remove every selected entry, or none, from the reviewed catalog revision."""
        ids = tuple(stable_ids)
        if not ids or len(set(ids)) != len(ids):
            raise ValueError("Seleção vazia ou com IDs repetidos.")
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_catalog_revision(conn, expected_catalog_revision)
            existing = {row[0] for row in conn.execute("SELECT stable_id FROM glossary_entries")}
            if any(stable_id not in existing for stable_id in ids):
                raise ValueError("Uma regra marcada não existe mais.")
            conn.executemany(
                "DELETE FROM glossary_entries WHERE stable_id = ?",
                ((stable_id,) for stable_id in ids),
            )
            self._compact_positions(conn)
            self._increment_catalog_revision(conn)
            snapshot = self._snapshot(conn)
        return self._committed_result(snapshot)

    def clear(self, expected_catalog_revision: int) -> MutationResult:
        """Clear exactly the catalog revision the user reviewed, atomically."""
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_catalog_revision(conn, expected_catalog_revision)
            conn.execute("DELETE FROM glossary_entries")
            self._increment_catalog_revision(conn)
            snapshot = self._snapshot(conn)
        return self._committed_result(snapshot)

    def deduplicate(self, expected_catalog_revision: int) -> MutationResult:
        """Keep the first full identity of a current snapshot and compact order."""
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_catalog_revision(conn, expected_catalog_revision)
            seen: set[tuple[str, str, str, str]] = set()
            normalize: list[GlossaryEntry] = []
            rows = conn.execute(
                """SELECT stable_id, original_text, replacement_text, rule_type, scope,
                          priority, position, revision, created_at, updated_at
                   FROM glossary_entries ORDER BY position, id"""
            ).fetchall()
            fields = ("original_text", "replacement_text", "rule_type", "scope", "priority")
            for row in rows:
                entry = GlossaryEntry(**dict(row))
                identity = canonical_identity(entry)
                if identity in seen:
                    conn.execute(
                        "DELETE FROM glossary_entries WHERE stable_id = ?", (entry.stable_id,)
                    )
                else:
                    seen.add(identity)
                    if any(row[field] != getattr(entry, field) for field in fields):
                        normalize.append(entry)
            for entry in normalize:
                conn.execute(
                    """UPDATE glossary_entries
                       SET original_text = ?, replacement_text = ?, rule_type = ?,
                           scope = ?, priority = ?, revision = revision + 1,
                           updated_at = CURRENT_TIMESTAMP
                       WHERE stable_id = ? AND revision = ?""",
                    (entry.original_text, entry.replacement_text, entry.rule_type,
                     entry.scope, entry.priority, entry.stable_id, entry.revision),
                )
            self._compact_positions(conn)
            conn.execute(
                """CREATE UNIQUE INDEX IF NOT EXISTS idx_glossary_canonical_identity
                   ON glossary_entries(original_text, replacement_text, rule_type, scope)"""
            )
            self._increment_catalog_revision(conn)
            result = MutationResult(self._snapshot(conn))
        return self._committed_result(result.snapshot)

    @staticmethod
    def _backup_file(source: Path, *, database: bool = False) -> str:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        base = source.with_name(f"{source.name}.{stamp}.bak")
        attempt = 0
        while True:
            target = base if attempt == 0 else base.with_name(f"{base.name}.{attempt}")
            try:
                with target.open("xb"):
                    pass
                break
            except FileExistsError:
                attempt += 1
        try:
            if database:
                with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as original:
                    with closing(sqlite3.connect(target)) as backup:
                        original.backup(backup)
            else:
                with source.open("rb") as original, target.open("wb") as backup:
                    shutil.copyfileobj(original, backup)
            return str(target)
        except BaseException:
            target.unlink(missing_ok=True)
            raise

    @staticmethod
    def _prepare_legacy(entries: Sequence[LegacyGlossaryEntry]) -> tuple[list[GlossaryEntry], tuple[MigrationDuplicate, ...]]:
        prepared = []
        duplicates = []
        seen = {}
        for source_position, raw in enumerate(entries, 1):
            if not isinstance(raw, (tuple, list)) or not 2 <= len(raw) <= 5:
                raise ValueError(f"Invalid legacy glossary entry at position {source_position}.")
            draft = validate_entry_draft(GlossaryEntryDraft(
                raw[0], raw[1], raw[2] if len(raw) >= 3 else None,
                raw[4] if len(raw) >= 5 else None,
                raw[3] if len(raw) >= 4 else GLOSSARY_PRIORITY_DEFAULT,
            ))
            entry = GlossaryEntry(
                stable_id=str(uuid4()), original_text=draft.original_text, replacement_text=draft.replacement_text,
                rule_type=draft.rule_type, scope=draft.scope, priority=draft.priority,
                position=len(prepared),
            )
            identity = canonical_identity(entry)
            if identity in seen:
                duplicates.append(MigrationDuplicate(seen[identity], source_position, identity))
            else:
                seen[identity] = source_position
                prepared.append(entry)
        return prepared, tuple(duplicates)

    @staticmethod
    def _insert_legacy_entry(conn: sqlite3.Connection, entry: GlossaryEntry) -> None:
        conn.execute(
            """INSERT INTO glossary_entries
               (stable_id, original_text, replacement_text, rule_type, priority,
                scope, position, revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (entry.stable_id, entry.original_text, entry.replacement_text,
             entry.rule_type, entry.priority, entry.scope, entry.position, entry.revision),
        )

    @staticmethod
    def _validate_migration(conn: sqlite3.Connection, expected: int) -> None:
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Migrated glossary failed SQLite integrity check.")
        rows = conn.execute(
            "SELECT original_text, replacement_text, rule_type, scope, position "
            "FROM glossary_entries ORDER BY position, id"
        ).fetchall()
        if len(rows) != expected or [row[4] for row in rows] != list(range(expected)):
            raise ValueError("Migrated glossary count or positions are invalid.")
        if len({tuple(row[:4]) for row in rows}) != expected:
            raise ValueError("Migrated glossary contains duplicate identities.")
        _require_stored_phases_and_scopes(rows)

    def _migration_completed(self) -> bool:
        if not Path(self.db_path).exists():
            return False
        with closing(self._connect()) as conn:
            tables = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            if not {"glossary_entries", "glossary_metadata"} <= tables:
                raise ValueError("Incompatible glossary catalog schema.")
            version = conn.execute(
                "SELECT value FROM glossary_metadata WHERE key = 'schema_version'"
            ).fetchone()
            if version is None or version[0] != str(CATALOG_SCHEMA_VERSION):
                raise ValueError("Incompatible glossary catalog version.")
            marker = conn.execute(
                "SELECT value FROM glossary_metadata WHERE key = 'migration_completed'"
            ).fetchone()
            return marker is not None and marker[0] == "1"

    def migrate_legacy(
        self,
        load_entries: Callable[[], Sequence[LegacyGlossaryEntry]],
        legacy_db_path: str | None = None,
    ) -> MigrationReport:
        """Import the legacy text once, after recoverable backups and before commit."""
        if self.mirror_path is None:
            raise ValueError("Legacy text path is required for migration backups.")
        source = Path(self.mirror_path)
        if self._migration_completed():
            return MigrationReport(migrated=False, imported_count=0)
        if not source.is_file():
            raise FileNotFoundError(f"Legacy glossary text is missing: {source}")

        backup_paths = self._migration_backups(source, legacy_db_path)
        backed_up_text = Path(backup_paths[0]).read_bytes()
        from .glossario import _read_default_scope

        default_scope = _validated_scope(_read_default_scope(backed_up_text.decode("utf-8"), str(source)))
        entries, duplicates = self._prepare_legacy(load_entries())
        destination = Path(self.db_path)
        stage, catalog = self._migration_target(destination)
        try:
            catalog.initialize()
            if not self._write_migration(catalog, entries, source, backed_up_text, default_scope):
                return MigrationReport(migrated=False, imported_count=0)
            if stage is not None and not self._publish_migration_stage(catalog, stage, destination):
                return MigrationReport(migrated=False, imported_count=0)
            mirror = self.export_legacy()
            return MigrationReport(
                True, len(entries), duplicates, tuple(backup_paths),
                mirror.mirror_pending, mirror.warning,
            )
        finally:
            if stage is not None:
                _remove_stage_files(stage, ("", "-wal", "-shm", ".lock"))

    def _migration_backups(self, source: Path, legacy_db_path: str | None) -> list[str]:
        backup_paths = [self._backup_file(source)]
        if legacy_db_path is not None and Path(legacy_db_path).exists():
            backup_paths.append(self._backup_file(Path(legacy_db_path), database=True))
        return backup_paths

    def _migration_target(self, destination: Path) -> tuple[Path | None, "GlossaryCatalog"]:
        """A staged catalog beside a missing destination, or this catalog itself."""
        if destination.exists():
            return None, self
        destination.parent.mkdir(parents=True, exist_ok=True)
        stage = destination.with_name(f".{destination.name}.migration-{uuid4().hex}.db")
        return stage, GlossaryCatalog(str(stage), self.mirror_path)

    def _write_migration(
        self, catalog: "GlossaryCatalog", entries: list[GlossaryEntry], source: Path,
        backed_up_text: bytes, default_scope: str,
    ) -> bool:
        """Insert and mark the migration; False when it was already completed."""
        with closing(catalog._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            marker = conn.execute(
                "SELECT value FROM glossary_metadata WHERE key = 'migration_completed'"
            ).fetchone()
            if marker is not None and marker[0] == "1":
                return False
            if conn.execute("SELECT COUNT(*) FROM glossary_entries").fetchone()[0]:
                raise ValueError("Unmarked catalog already contains glossary entries.")
            for entry in entries:
                self._insert_legacy_entry(conn, entry)
            self._validate_migration(conn, len(entries))
            if source.read_bytes() != backed_up_text:
                raise ValueError("Legacy glossary text changed during migration.")
            conn.execute(
                "INSERT INTO glossary_metadata (key, value) VALUES ('migration_completed', '1')"
            )
            self._set_metadata(conn, "legacy_mirror_hash", hashlib.sha256(backed_up_text).hexdigest())
            self._set_metadata(conn, "default_scope", default_scope)
            self._set_metadata(conn, "mirror_pending", "1")
        return True

    def _publish_migration_stage(self, catalog: "GlossaryCatalog", stage: Path, destination: Path) -> bool:
        """Move the staged catalog into place; False when a concurrent migration won."""
        with closing(catalog._connect()) as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        with _catalog_access(self._access_key):
            if destination.exists():
                if self._migration_completed():
                    return False
                raise FileExistsError(f"Catalog appeared during migration: {destination}")
            # The stage is complete and lives beside the destination.
            # Atomic replace under the stable sidecar lock works even
            # when the filesystem has no hard-link support. The check
            # above preserves a concurrent winner.
            os.replace(stage, destination)
        return True
