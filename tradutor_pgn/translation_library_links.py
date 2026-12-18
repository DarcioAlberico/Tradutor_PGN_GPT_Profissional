"""Vínculos locais entre pacotes e ocorrências do banco de traduções."""
from dataclasses import dataclass
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from uuid import UUID


@dataclass(frozen=True)
class ReviewLink:
    source_file: str
    source_language: str
    target_language: str


@dataclass(frozen=True)
class ReviewResolution:
    status: str
    link: ReviewLink | None = None


@dataclass(frozen=True)
class ReviewProgress:
    status: str
    total: int | None = None
    verified: int | None = None
    pending: int | None = None
    doubt: int | None = None
    rejected: int | None = None
    pending_warnings: int | None = None

    @property
    def pending_without_warnings(self):
        if self.pending is None or self.pending_warnings is None:
            return None
        return self.pending - self.pending_warnings


def _cancel_requested(should_cancel):
    return should_cancel is not None and should_cancel()


def bundle_review_progress(database_path, directory, *, should_cancel=None):
    """Conta comentários distintos do vínculo, sem gravar dados de revisão."""
    if _cancel_requested(should_cancel):
        return ReviewProgress("canceled")
    resolution = resolve_bundle_review(database_path, directory, should_cancel=should_cancel)
    if _cancel_requested(should_cancel):
        return ReviewProgress("canceled")
    if resolution.status != "ready" or resolution.link is None:
        return ReviewProgress(resolution.status)
    try:
        return _linked_progress(database_path, directory, resolution.link, should_cancel)
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError):
        return ReviewProgress("unavailable")


def _linked_progress(database_path, directory, link, should_cancel):
    from .database import get_review_status_counts
    from .translation_library import _read_manifest_bytes

    manifest_path = Path(directory) / "manifesto.json"
    manifest_before = _read_manifest_bytes(manifest_path)
    bundle_id = json.loads(manifest_before.decode("utf-8"))["bundle_id"]
    uri = Path(database_path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as connection:
        if resolve_link(connection, bundle_id) != link:
            return ReviewProgress("unavailable")
        if _cancel_requested(should_cancel):
            return ReviewProgress("canceled")
        counts = get_review_status_counts(
            connection.cursor(), link.target_language,
            source_language=link.source_language, source_file=link.source_file,
        )
    if _cancel_requested(should_cancel):
        return ReviewProgress("canceled")
    if manifest_before != _read_manifest_bytes(manifest_path):
        return ReviewProgress("unavailable")
    if not counts["total"]:
        return ReviewProgress("no_occurrences")
    return ReviewProgress("ready", counts["total"], counts["verified"], counts["pending"],
                          counts["doubt"], counts["rejected"], counts["pending_warnings"])


def _validated_id(value):
    try:
        parsed = UUID(value)
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("identificador inválido") from exc
    if parsed.version != 4 or str(parsed) != value:
        raise ValueError("identificador inválido")
    return value


def register_link(connection, bundle_id, source_file, source_language, target_language):
    """Registra vínculo imutável na transação do chamador."""
    bundle_id = _validated_id(bundle_id)
    connection.execute("CREATE TABLE IF NOT EXISTS library_bundle_links ("
                       "bundle_id TEXT PRIMARY KEY, source_file TEXT NOT NULL, "
                       "source_language TEXT NOT NULL, target_language TEXT NOT NULL)")
    connection.execute("INSERT INTO library_bundle_links "
                       "(bundle_id, source_file, source_language, target_language) VALUES (?, ?, ?, ?)",
                       (bundle_id, source_file, source_language or "", target_language))


def resolve_link(connection, bundle_id):
    """Consulta sem criar tabelas; bancos anteriores não têm vínculo."""
    bundle_id = _validated_id(bundle_id)
    table = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='library_bundle_links'").fetchone()
    if table is None:
        return None
    row = connection.execute("SELECT source_file, source_language, target_language "
                             "FROM library_bundle_links WHERE bundle_id=?", (bundle_id,)).fetchone()
    return ReviewLink(*row) if row else None


_OCCURRENCE_QUERY = ("SELECT 1 FROM occurrences o JOIN comments c ON c.id=o.comment_id "
                     "WHERE o.source_file=? AND c.source_language=? AND c.target_language=? LIMIT 1")


def resolve_bundle_review(database_path, directory, *, should_cancel=None):
    """Localiza origem por identificador, integridade e ocorrências do par."""
    from .translation_library import _legacy_bundle

    directory = Path(directory)
    try:
        if _cancel_requested(should_cancel):
            return ReviewResolution("canceled")
        if directory.is_symlink() or not directory.is_dir():
            return ReviewResolution("unavailable")
        manifest_path = directory / "manifesto.json"
        if not manifest_path.exists() and not manifest_path.is_symlink():
            bundle = _legacy_bundle(directory)
            return _find_compatible_review(database_path, bundle, should_cancel=should_cancel) if bundle.status == "legacy" else ReviewResolution("unlinked")
        return _resolve_manifest_review(database_path, directory, manifest_path, should_cancel)
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        return ReviewResolution("unavailable")


def _link_contradicts_bundle(link, bundle):
    """O vínculo gravado não descreve este pacote ou usa idioma desconhecido."""
    from .app_config import LANGUAGE_NAMES

    return (bundle.status != "ready" or link.target_language != bundle.target_language or
            link.source_language != (bundle.source_language or "") or
            link.target_language not in LANGUAGE_NAMES or
            (link.source_language and link.source_language not in LANGUAGE_NAMES))


def _resolve_manifest_review(database_path, directory, manifest_path, should_cancel):
    from .translation_library import _manifest_bundle, _read_manifest_bytes, verify_bundle

    integrity = verify_bundle(directory, should_cancel=should_cancel)
    if integrity.status == "canceled":
        return ReviewResolution("canceled")
    if integrity.status != "verified":
        return ReviewResolution("integrity")
    bundle = _manifest_bundle(directory)
    manifest = json.loads(_read_manifest_bytes(manifest_path).decode("utf-8"))
    bundle_id = manifest.get("bundle_id")
    if not bundle_id:
        return _find_compatible_review(database_path, bundle, should_cancel=should_cancel)
    _validated_id(bundle_id)
    uri = Path(database_path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as conn:
        link = resolve_link(conn, bundle_id)
        if link is None:
            return _find_compatible_review(database_path, bundle, should_cancel=should_cancel)
        if _link_contradicts_bundle(link, bundle):
            return ReviewResolution("unlinked")
        found = conn.execute(
            _OCCURRENCE_QUERY, (link.source_file, link.source_language, link.target_language),
        ).fetchone()
    return ReviewResolution("ready", link) if found else ReviewResolution("no_occurrences")


def _stable_hash(path, should_cancel):
    """(assinatura, sha256) se o arquivo não mudou durante a leitura; `None` se mudou."""
    from .translation_library import _hash_file, _signature

    signature = _signature(path)
    digest = _hash_file(path, should_cancel)
    return None if _signature(path) != signature else (signature, digest)


@dataclass(frozen=True)
class _OriginalSnapshot:
    path: Path
    signature: tuple
    digest: str
    manifest_path: Path
    manifest_bytes: bytes | None

    def changed(self, signatures):
        """Original, candidatos ou manifesto mudaram depois de lidos."""
        from .translation_library import _read_manifest_bytes, _signature

        return (_signature(self.path) != self.signature or
                any(_signature(path) != signature for path, (signature, _) in signatures.items()) or
                (self.manifest_bytes is not None and _read_manifest_bytes(self.manifest_path) != self.manifest_bytes))


def _manifest_integrity_problem(bundle, manifest_before, should_cancel):
    from .translation_library import verify_bundle

    if manifest_before is None:
        return None
    verified = verify_bundle(bundle.directory, should_cancel=should_cancel)
    if verified.status == "canceled":
        return ReviewResolution("canceled")
    if verified.status != "verified":
        return ReviewResolution("integrity")
    return None


def _snapshot_original(bundle, should_cancel):
    """Fotografia do original do pacote, ou a resolução que encerra a busca."""
    from .translation_library import _read_manifest_bytes

    original = bundle.original
    if original is None or bundle.directory.is_symlink():
        return ReviewResolution("unavailable")
    manifest_path = bundle.directory / "manifesto.json"
    manifest_before = _read_manifest_bytes(manifest_path) if bundle.status == "ready" else None
    problem = _manifest_integrity_problem(bundle, manifest_before, should_cancel)
    if problem is not None:
        return problem
    stable = _stable_hash(original, should_cancel)
    if stable is None:
        return ReviewResolution("unavailable")
    if manifest_before is not None and stable[1] != json.loads(manifest_before.decode("utf-8"))["files"]["original"]["sha256"]:
        return ReviewResolution("integrity")
    return _OriginalSnapshot(original, stable[0], stable[1], manifest_path, manifest_before)


def _is_candidate(filename, source, target, bundle):
    """Ocorrência de um arquivo com o mesmo nome e um par de idiomas aceitável."""
    from .app_config import LANGUAGE_NAMES

    if not isinstance(filename, str) or Path(filename).name.casefold() != bundle.original.name.casefold():
        return False
    if target not in LANGUAGE_NAMES or (source and source not in LANGUAGE_NAMES):
        return False
    return not (bundle.status == "ready" and (target != bundle.target_language or source != (bundle.source_language or "")))


def _candidate_links(conn, bundle, should_cancel):
    """Origens candidatas no banco; `None` se passam de cem."""
    from .translation_library import _check_integrity_canceled

    rows = conn.execute(
        "SELECT DISTINCT o.source_file, c.source_language, c.target_language "
        "FROM occurrences o JOIN comments c ON c.id=o.comment_id"
    )
    candidates = []
    for filename, source, target in rows:
        _check_integrity_canceled(should_cancel)
        if _is_candidate(filename, source, target, bundle):
            candidates.append(ReviewLink(filename, source or "", target))
            if len(candidates) > 100:
                return None
    return candidates


def _matching_candidates(candidates, original_hash, should_cancel):
    """(candidatos com o conteúdo do original, assinaturas lidas); `None` se um mudou."""
    from .translation_library import _check_integrity_canceled

    signatures = {}
    matching = []
    for candidate in candidates:
        _check_integrity_canceled(should_cancel)
        path = Path(candidate.source_file)
        if path not in signatures:
            stable = _stable_hash(path, should_cancel)
            if stable is None:
                return None
            signatures[path] = stable
        if signatures[path][1] == original_hash:
            matching.append(candidate)
    return matching, signatures


def _compatible_outcome(matching):
    if len(matching) > 1:
        return ReviewResolution("ambiguous")
    return ReviewResolution("compatible", matching[0]) if matching else ReviewResolution("unlinked")


def _find_compatible_review(database_path, bundle, *, should_cancel=None):
    """Compara originais, sem gravar nem alegar que são a mesma execução."""
    from .translation_library import IntegrityVerificationCanceled, _check_integrity_canceled

    try:
        _check_integrity_canceled(should_cancel)
        snapshot = _snapshot_original(bundle, should_cancel)
        if isinstance(snapshot, ReviewResolution):
            return snapshot
        uri = Path(database_path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=2)) as conn:
            candidates = _candidate_links(conn, bundle, should_cancel)
        if candidates is None:
            return ReviewResolution("ambiguous")
        compared = _matching_candidates(candidates, snapshot.digest, should_cancel)
        if compared is None or snapshot.changed(compared[1]):
            return ReviewResolution("unavailable")
        return _compatible_outcome(compared[0])
    except IntegrityVerificationCanceled:
        return ReviewResolution("canceled")
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        return ReviewResolution("unavailable")
