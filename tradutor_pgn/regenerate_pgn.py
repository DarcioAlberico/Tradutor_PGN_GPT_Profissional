"""Recriação local de um pacote usando as traduções já salvas."""
from contextlib import closing
from dataclasses import dataclass
import json
import hashlib
import io
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from .database import load_translation_cache
from .pgn_utils import detect_encoding_from_bytes, extract_comments_from_content, generate_translated_pgn
from .translation_library import LibraryBundle, _legacy_bundle, _manifest_bundle, _read_manifest_bytes, verify_bundle
from .translation_library_links import ReviewLink, register_link, resolve_bundle_review, resolve_link
from .translation_output import _PublicationCanceled, publish_translation_bundle, source_sha256


def _read_original(path, should_cancel):
    digest = hashlib.sha256()
    with path.open("rb") as source, io.BytesIO() as buffer:
        while True:
            if should_cancel():
                raise _PublicationCanceled()
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            buffer.write(chunk)
        return buffer.getvalue(), digest.hexdigest()


@dataclass(frozen=True)
class RegenerationResult:
    status: str
    missing: int = 0
    bundle_dir: str | None = None
    translated_path: str | None = None
    link_saved: bool = False
    link: ReviewLink | None = None
    unsupported: int = 0
    missing_examples: tuple[str, ...] = ()


def _resolution_stop(resolution, confirmed_link):
    """Resultado que encerra a recriação antes de ler o pacote; `None` se ela segue."""
    if resolution.status == "canceled":
        return RegenerationResult("canceled")
    if resolution.status == "compatible" and resolution.link is not None and confirmed_link is None:
        return RegenerationResult("compatible", link=resolution.link)
    if (resolution.link is None or resolution.status not in ("ready", "compatible") or
            (resolution.status == "compatible" and resolution.link != confirmed_link)):
        return RegenerationResult("unavailable")
    return None


@dataclass(frozen=True)
class _PackageSnapshot:
    bundle: LibraryBundle
    manifest_path: Path
    manifest_before: bytes | None
    manifest: dict | None
    source_hash: str | None


def _manifested_package(directory, manifest_path, canceled):
    manifest_before = _read_manifest_bytes(manifest_path)
    integrity = verify_bundle(directory, should_cancel=canceled)
    if integrity.status == "canceled":
        return RegenerationResult("canceled")
    if integrity.status != "verified" or _read_manifest_bytes(manifest_path) != manifest_before:
        return RegenerationResult("unavailable")
    bundle = _manifest_bundle(directory)
    manifest = json.loads(manifest_before.decode("utf-8"))
    return _PackageSnapshot(bundle, manifest_path, manifest_before, manifest, manifest["files"]["original"]["sha256"])


def _package_snapshot(directory, canceled):
    """Fotografia do pacote antigo, ou o resultado que encerra a recriação."""
    manifest_path = directory / "manifesto.json"
    if manifest_path.exists() or manifest_path.is_symlink():
        snapshot = _manifested_package(directory, manifest_path, canceled)
        if isinstance(snapshot, RegenerationResult):
            return snapshot
    else:
        snapshot = _PackageSnapshot(_legacy_bundle(directory), manifest_path, None, None, None)
    if snapshot.bundle.status not in ("ready", "legacy") or snapshot.bundle.original is None:
        return RegenerationResult("unavailable")
    return snapshot


def _has_occurrences(conn, link):
    return conn.execute(
        "SELECT 1 FROM occurrences o JOIN comments c ON c.id=o.comment_id "
        "WHERE o.source_file=? AND c.source_language=? AND c.target_language=? LIMIT 1",
        (link.source_file, link.source_language, link.target_language)).fetchone() is not None


def _compatible_source_matches(conn, link, original, actual_hash, canceled):
    """A origem confirmada ainda tem o nome e o conteúdo do original e ocorrências do par."""
    if (Path(link.source_file).name.casefold() != original.name.casefold() or
            source_sha256(link.source_file, canceled) != actual_hash):
        return False
    return _has_occurrences(conn, link)


def _checked_original(conn, resolution, snapshot, canceled):
    """(bytes, sha256) do original se ele ainda é o do vínculo; `None` se não."""
    link = resolution.link
    if resolution.status == "ready" and resolve_link(conn, snapshot.manifest["bundle_id"]) != link:
        return None
    raw, actual_hash = _read_original(snapshot.bundle.original, canceled)
    if snapshot.source_hash is not None and actual_hash != snapshot.source_hash:
        return None
    if resolution.status == "compatible" and not _compatible_source_matches(
            conn, link, snapshot.bundle.original, actual_hash, canceled):
        return None
    return raw, actual_hash


def _saved_translations(conn, link, comments):
    cache = load_translation_cache(conn.cursor(), link.target_language, comments,
                                   source_language=link.source_language)
    return {key: value for key, value in cache.items() if isinstance(value, str) and value.strip()}


@dataclass(frozen=True)
class _LoadedSource:
    source_hash: str
    encoding: str
    content: str
    info: dict
    comments: list
    cache: dict


def _load_source(database_path, resolution, snapshot, canceled):
    """Lê original e traduções salvas numa só transação de leitura do banco."""
    link = resolution.link
    uri = Path(database_path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as conn:
        conn.execute("BEGIN")
        checked = _checked_original(conn, resolution, snapshot, canceled)
        if checked is None:
            return RegenerationResult("unavailable")
        raw, source_hash = checked
        del checked
        encoding = detect_encoding_from_bytes(raw)
        content = raw.decode(encoding, errors="replace")
        del raw
        info = extract_comments_from_content(content)
        if info["semicolon_comments"]:
            return RegenerationResult("unsupported", unsupported=info["semicolon_comments"])
        comments = list(dict.fromkeys(info["comments"]))
        cache = _saved_translations(conn, link, comments)
    return _LoadedSource(source_hash, encoding, content, info, comments, cache)


def _missing_translations(comments, cache):
    """(quantos faltam, até cinco exemplos encurtados)."""
    missing = 0
    examples = []
    for comment in comments:
        if comment not in cache:
            missing += 1
            if len(examples) < 5:
                examples.append(comment if len(comment) <= 140 else comment[:139] + "…")
    return missing, tuple(examples)


def _package_changed(directory, snapshot):
    if snapshot.manifest_before is not None:
        return _read_manifest_bytes(snapshot.manifest_path) != snapshot.manifest_before
    return snapshot.manifest_path.exists() or _legacy_bundle(directory) != snapshot.bundle


def _publication_stop(directory, snapshot, loaded, canceled):
    """Resultado que impede publicar o que foi lido; `None` se pode publicar."""
    missing, examples = _missing_translations(loaded.comments, loaded.cache)
    if canceled():
        return RegenerationResult("canceled")
    if missing:
        return RegenerationResult("missing", missing=missing, missing_examples=examples)
    if _package_changed(directory, snapshot):
        return RegenerationResult("unavailable")
    return None


def _save_link(database_path, bundle_id, link):
    link_saved = False
    try:
        writable = Path(database_path).resolve().as_uri() + "?mode=rw"
        with closing(sqlite3.connect(writable, uri=True, timeout=2)) as conn:
            register_link(conn, bundle_id, link.source_file, link.source_language, link.target_language)
            conn.commit()
            link_saved = True
    except (sqlite3.Error, OSError, ValueError):
        pass
    return link_saved


def _publish_regenerated(database_path, output_root, snapshot, loaded, link, canceled, use_bom, wrap_columns):
    original = snapshot.bundle.original
    flag = SimpleNamespace(is_set=canceled)
    def generate(path):
        return generate_translated_pgn(str(original), path, loaded.cache, loaded.info["positions"],
                                       use_bom=use_bom, wrap_columns=wrap_columns,
                                       content=loaded.content, encoding=loaded.encoding, cancel_flag=flag)
    result = publish_translation_bundle(str(original), link.target_language, str(output_root), generate,
                                        is_canceled=canceled, expected_source_sha256=loaded.source_hash,
                                        source_language=link.source_language)
    if result.status != "published":
        return RegenerationResult(result.status, missing=0)
    link_saved = _save_link(database_path, result.bundle_id, link)
    return RegenerationResult("published", 0, result.bundle_dir, result.translated_path, link_saved)


def regenerate_bundle(database_path, directory, output_root, *, should_cancel=None, use_bom=False, wrap_columns=0,
                      confirmed_link=None):
    """Usa uma fotografia do banco e publica nova versão sem chamadas de rede."""
    canceled = should_cancel or (lambda: False)
    if canceled():
        return RegenerationResult("canceled")
    try:
        resolution = resolve_bundle_review(database_path, directory, should_cancel=canceled)
        stop = _resolution_stop(resolution, confirmed_link)
        if stop is not None:
            return stop
        directory = Path(directory)
        snapshot = _package_snapshot(directory, canceled)
        if isinstance(snapshot, RegenerationResult):
            return snapshot
        loaded = _load_source(database_path, resolution, snapshot, canceled)
        if isinstance(loaded, RegenerationResult):
            return loaded
        stop = _publication_stop(directory, snapshot, loaded, canceled)
        if stop is not None:
            return stop
        return _publish_regenerated(database_path, output_root, snapshot, loaded, resolution.link, canceled,
                                    use_bom, wrap_columns)
    except _PublicationCanceled:
        return RegenerationResult("canceled")
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        return RegenerationResult("unavailable")
