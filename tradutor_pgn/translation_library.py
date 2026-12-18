"""Leitura local e não destrutiva dos pacotes de tradução."""
from __future__ import annotations

import json
import hashlib
import re
import unicodedata
import os
import stat
import time
import math
import operator
from bisect import insort
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path, PureWindowsPath

from .app_config import LANGUAGE_NAMES

MAX_MANIFEST_BYTES = 1024 * 1024
LIBRARY_STATUS_LABELS = {"ready": "Com manifesto", "legacy": "Sem manifesto",
                         "incomplete": "Incompleto", "invalid": "Manifesto inválido"}
_HASH = re.compile(r"[0-9a-f]{64}")
_STAGING_NAME = re.compile(r"^\..+\.tmp-.+$")
# Onde a manutenção dos temporários os põe em quarentena (RG-000B); nunca é
# listada como pacote.
QUARANTINE_DIRNAME = ".temporarios-descartados"


@dataclass(frozen=True)
class StagingEntry:
    name: str
    age_seconds: float


@dataclass(frozen=True)
class StagingInspection:
    total: int
    entries: tuple[StagingEntry, ...]
    min_age_seconds: float = 86400
    future_count: int = 0
    recent_count: int = 0


class StagingInspectionCanceled(Exception):
    """A inspeção foi cancelada; nenhum resultado parcial é apresentado."""


@dataclass(frozen=True)
class StagingDetail:
    name: str
    status: str
    pgn_files: int | None = None
    manifest_present: bool | None = None
    other_entries: int | None = None


@dataclass(frozen=True)
class StagingVerification:
    name: str
    status: str


def _check_inspection_limits(max_entries, min_age_seconds):
    if (not isinstance(max_entries, int) or isinstance(max_entries, bool) or max_entries < 0
            or not isinstance(min_age_seconds, (int, float)) or isinstance(min_age_seconds, bool)
            or not math.isfinite(min_age_seconds) or min_age_seconds < 0):
        raise ValueError("Limites de inspeção inválidos")


def _check_staging_canceled(should_cancel):
    if should_cancel is not None and should_cancel():
        raise StagingInspectionCanceled()


def _is_real_directory(info):
    """Pasta comum: nem arquivo nem ponto de nova análise (junção, link)."""
    return stat.S_ISDIR(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400


def _staging_mtime(item):
    """Data da pasta temporária de publicação; `None` se o item não é uma."""
    if not _STAGING_NAME.fullmatch(item.name):
        return None
    info = item.stat(follow_symlinks=False)
    return info.st_mtime if _is_real_directory(info) else None


def _keep_oldest(entries, max_entries, name, age):
    """Mantém em `entries`, ordenadas, só as `max_entries` pastas mais antigas."""
    if not max_entries:
        return
    key = (-age, name.casefold(), name)
    if len(entries) < max_entries or key < entries[-1][0]:
        insort(entries, (key, StagingEntry(name, age)), key=lambda pair: pair[0])
        if len(entries) > max_entries:
            entries.pop()


def inspect_staging_directories(root, *, now=None, min_age_seconds=86400, max_entries=20, should_cancel=None):
    """Lista temporários antigos sem abri-los; idade não comprova abandono."""
    _check_inspection_limits(max_entries, min_age_seconds)
    _check_staging_canceled(should_cancel)
    now = time.time() if now is None else now
    entries = []
    total = 0
    future_count = 0
    recent_count = 0
    try:
        iterator = os.scandir(root)
    except FileNotFoundError:
        return StagingInspection(0, (), min_age_seconds)
    with iterator as entries_iterator:
        for item in entries_iterator:
            _check_staging_canceled(should_cancel)
            mtime = _staging_mtime(item)
            if mtime is None:
                continue
            age = now - mtime
            if age < 0:
                future_count += 1
            elif age >= min_age_seconds:
                total += 1
                _keep_oldest(entries, max_entries, item.name, age)
            else:
                recent_count += 1
    return StagingInspection(total, tuple(entry for _, entry in entries), min_age_seconds, future_count, recent_count)


def format_staging_inspection(result):
    age = result.min_age_seconds
    threshold = f"{int(age // 3600)} hora(s)" if age >= 3600 and age % 3600 == 0 else f"{age:g} segundo(s)"
    lines = [f"{result.total} pasta(s) temporária(s) com pelo menos {threshold}."]
    for entry in result.entries:
        name = entry.name.replace("\r", " ").replace("\n", " ")
        if len(name) > 100:
            name = name[:99] + "…"
        lines.append(f"• {name} — {int(entry.age_seconds // 3600)} h")
    remaining = result.total - len(result.entries)
    if remaining:
        lines.append(f"Outras {remaining} pasta(s) não exibidas.")
    if result.future_count:
        lines.append(f"{result.future_count} pasta(s) com data futura não puderam ser classificadas por idade.")
    if result.recent_count:
        lines.append(f"{result.recent_count} pasta(s) temporária(s) recente(s), abaixo do limite de idade.")
    lines.append("A idade não comprova abandono: uma tradução pode estar ativa. Nada foi removido.")
    return "\n".join(lines)


def inspect_staging_details(root, *, now=None, min_age_seconds=86400, max_entries=20, should_cancel=None):
    """Conta metadados das pastas mais antigas sem abrir os arquivos."""
    listing = inspect_staging_directories(root, now=now, min_age_seconds=min_age_seconds,
                                          max_entries=max_entries, should_cancel=should_cancel)
    details = []
    for item in listing.entries:
        _check_staging_canceled(should_cancel)
        details.append(_staging_detail(Path(root) / item.name, item.name, should_cancel))
    return tuple(details)


def _count_staging_children(folder, should_cancel):
    """(PGNs, manifesto presente, outras entradas), só pelos metadados."""
    pg = other = 0
    manifest = False
    with os.scandir(folder) as iterator:
        for child in iterator:
            _check_staging_canceled(should_cancel)
            info = child.stat(follow_symlinks=False)
            regular = stat.S_ISREG(info.st_mode) and not (getattr(info, "st_file_attributes", 0) & 0x400)
            if regular and child.name.casefold() == "manifesto.json":
                manifest = True
            elif regular and child.name.lower().endswith(".pgn"):
                pg += 1
            else:
                other += 1
    return pg, manifest, other


def _staging_detail(folder, name, should_cancel):
    try:
        before = folder.stat(follow_symlinks=False)
        if not _is_real_directory(before):
            raise OSError("Pasta alterada")
        pg, manifest, other = _count_staging_children(folder, should_cancel)
        after = folder.stat(follow_symlinks=False)
        if (before.st_dev, before.st_ino, before.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_mtime_ns):
            return StagingDetail(name, "changed")
        return StagingDetail(name, "ok", pg, manifest, other)
    except OSError:
        return StagingDetail(name, "inaccessible")


def format_staging_details(details, *, include_recent=False):
    age = "de qualquer idade" if include_recent else "antigas"
    lines = [f"Detalhes de até 20 pastas temporárias {age} (as mais antigas primeiro):"]
    for item in details:
        name = item.name.replace("\r", " ").replace("\n", " ")[:100]
        if item.status == "ok":
            lines.append(f"• {name}: {item.pgn_files} PGN(s), manifesto "
                         f"{'presente' if item.manifest_present else 'ausente'}, {item.other_entries} outra(s) entrada(s).")
        else:
            lines.append(f"• {name}: não foi possível obter uma fotografia estável.")
    if not details:
        lines.append("Nenhuma pasta temporária encontrada para o período selecionado.")
    lines.append("A contagem não comprova integridade, abandono ou possibilidade de recuperação. Nada foi alterado.")
    return "\n".join(lines)


def verify_staging_bundles(root, *, now=None, min_age_seconds=86400, max_entries=20, should_cancel=None):
    """Compara hashes dos temporários mais antigos com seus manifestos, sem gravar."""
    listing = inspect_staging_directories(root, now=now, min_age_seconds=min_age_seconds,
                                          max_entries=max_entries, should_cancel=should_cancel)
    results = []
    for item in listing.entries:
        if should_cancel is not None and should_cancel():
            raise StagingInspectionCanceled()
        result = verify_bundle(Path(root) / item.name, should_cancel=should_cancel)
        if result.status == "canceled" or (should_cancel is not None and should_cancel()):
            raise StagingInspectionCanceled()
        results.append(StagingVerification(item.name, result.status))
    return tuple(results)


def format_staging_verification(results, *, include_recent=False):
    labels = {"verified": "hashes coincidem", "mismatch": "hashes divergentes",
              "changed": "alterado durante leitura", "unavailable": "não verificável"}
    age = "de qualquer idade" if include_recent else "antigas"
    lines = [f"Verificação de até 20 pastas temporárias {age} (as mais antigas primeiro):"]
    for item in results:
        name = item.name.replace("\r", " ").replace("\n", " ")[:100]
        lines.append(f"• {name}: {labels.get(item.status, 'não verificável')}.")
    if not results:
        lines.append("Nenhuma pasta temporária encontrada para o período selecionado.")
    lines.append("A coincidência não comprova procedência nem abandono. Nada foi publicado ou alterado.")
    return "\n".join(lines)


@dataclass(frozen=True)
class LibraryBundle:
    directory: Path
    status: str
    original: Path | None = None
    translated: Path | None = None
    source_language: str | None = None
    target_language: str | None = None
    provider: str | None = None
    created_at: str | None = None
    failed_comments: int | None = None


@dataclass(frozen=True)
class IntegrityResult:
    status: str
    original_ok: bool | None = None
    translation_ok: bool | None = None


class IntegrityVerificationCanceled(Exception):
    """A verificação foi interrompida sem produzir resultado parcial."""


def _check_integrity_canceled(should_cancel):
    if should_cancel is not None and should_cancel():
        raise IntegrityVerificationCanceled()


def _hash_file(path, should_cancel=None):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            _check_integrity_canceled(should_cancel)
            block = stream.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _signature(path):
    if path.is_symlink():
        raise OSError("link simbólico")
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read_manifest_bytes(path):
    if path.is_symlink():
        raise OSError("link simbólico")
    with path.open("rb") as stream:
        data = stream.read(MAX_MANIFEST_BYTES + 1)
    if len(data) > MAX_MANIFEST_BYTES:
        raise ValueError("manifesto excede limite")
    return data


def _hash_pair(original, translation, should_cancel):
    if should_cancel is None:
        return _hash_file(original), _hash_file(translation)
    original_hash = _hash_file(original, should_cancel)
    translation_hash = _hash_file(translation, should_cancel)
    _check_integrity_canceled(should_cancel)
    return original_hash, translation_hash


def _manifest_names_match(files, original, translation):
    return files["original"]["path"] == original.name and files["translation"]["path"] == translation.name


def _compare_hashes(files, original_hash, translation_hash):
    original_ok = original_hash == files["original"]["sha256"]
    translation_ok = translation_hash == files["translation"]["sha256"]
    return IntegrityResult("verified" if original_ok and translation_ok else "mismatch",
                           original_ok, translation_ok)


def verify_bundle(directory, *, should_cancel=None):
    """Compara hashes sem alterar arquivos; não autentica sua procedência."""
    directory = Path(directory)
    try:
        _check_integrity_canceled(should_cancel)
        if directory.is_symlink() or not directory.is_dir():
            return IntegrityResult("unavailable")
        manifest_path = directory / "manifesto.json"
        manifest_before = _read_manifest_bytes(manifest_path)
        bundle = _manifest_bundle(directory)
        if bundle.status != "ready":
            return IntegrityResult("unavailable")
        files = json.loads(manifest_before.decode("utf-8"))["files"]
        original, translation = bundle.original, bundle.translated
        if not _manifest_names_match(files, original, translation):
            return IntegrityResult("changed")
        before = (_signature(original), _signature(translation))
        hashes = _hash_pair(original, translation, should_cancel)
        if (manifest_before != _read_manifest_bytes(manifest_path) or
                before != (_signature(original), _signature(translation))):
            return IntegrityResult("changed")
        return _compare_hashes(files, *hashes)
    except IntegrityVerificationCanceled:
        return IntegrityResult("canceled")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        return IntegrityResult("unavailable")


def _valid_name(value):
    if not isinstance(value, str) or not value or value in (".", ".."):
        return False
    windows = PureWindowsPath(value)
    return ("/" not in value and "\\" not in value and ":" not in value and not windows.drive
            and not windows.root and Path(value).suffix.lower() == ".pgn")


def _load_manifest(directory):
    """Dicionário do manifesto na versão 1; `ValueError` se não for um."""
    manifest_path = directory / "manifesto.json"
    if manifest_path.is_symlink():
        raise ValueError("symlink")
    with manifest_path.open("rb") as stream:
        payload = stream.read(MAX_MANIFEST_BYTES + 1)
    if len(payload) > MAX_MANIFEST_BYTES:
        raise ValueError("oversized")
    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("schema")
    return data


def _manifest_file_names(files):
    """Nomes do original e da tradução, validados contra caminhos e hashes ruins."""
    names = []
    for kind in ("original", "translation"):
        entry = files[kind]
        name, digest = entry["path"], entry["sha256"]
        if not _valid_name(name) or not isinstance(digest, str) or not _HASH.fullmatch(digest):
            raise ValueError("file")
        names.append(name)
    if names[0].casefold() == names[1].casefold():
        raise ValueError("same file")
    return names


def _manifest_text_metadata(data):
    """(origem, destino, motor, criação): textos ou ausentes; destino e criação obrigatórios."""
    source, target, provider, created = (data.get(key) for key in
                                        ("source_language", "target_language", "execution_provider", "created_at_utc"))
    if any(value is not None and not isinstance(value, str) for value in (source, target, provider, created)):
        raise ValueError("metadata")
    if not target or not created:
        raise ValueError("metadata")
    return source, target, provider, created


def _manifest_metadata(data):
    """(origem, destino, motor, criação, falhas) validados."""
    source, target, provider, created = _manifest_text_metadata(data)
    failed_comments = data.get("failed_comments")
    if failed_comments is not None and (type(failed_comments) is not int or failed_comments < 0):
        raise ValueError("failed comments")
    parsed = datetime.fromisoformat(created)
    if parsed.tzinfo is None:
        raise ValueError("timezone")
    return source, target, provider, created, failed_comments


def _manifest_bundle(directory):
    try:
        data = _load_manifest(directory)
        names = _manifest_file_names(data["files"])
        paths = [directory / name for name in names]
        if any(path.is_symlink() or not path.is_file() for path in paths):
            return LibraryBundle(directory, "incomplete")
        return LibraryBundle(directory, "ready", paths[0], paths[1], *_manifest_metadata(data))
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return LibraryBundle(directory, "invalid")


def _regular_pgn_files(directory):
    return [path for path in directory.iterdir()
            if path.suffix.lower() == ".pgn" and not path.is_symlink() and path.is_file()]


def _legacy_bundle(directory):
    try:
        files = _regular_pgn_files(directory)
        translated = [path for path in files if path.stem.casefold() == directory.name.casefold()]
        if len(files) == 2 and len(translated) == 1:
            original = next(path for path in files if path != translated[0])
            return LibraryBundle(directory, "legacy", original, translated[0])
    except OSError:
        pass
    return LibraryBundle(directory, "incomplete")


class LibraryScanCanceled(Exception):
    """A leitura foi cancelada e não retorna uma lista parcial."""


def list_bundles(root, *, should_cancel=None):
    """Lista pacotes em um nível, sem ler o conteúdo dos PGNs nem modificá-los."""
    root = Path(root)
    def check_cancel():
        if should_cancel is not None and should_cancel():
            raise LibraryScanCanceled()
    check_cancel()
    try:
        directories = []
        for path in root.iterdir():
            check_cancel()
            if _is_bundle_directory(path):
                directories.append(path)
    except FileNotFoundError:
        return []
    result = []
    for directory in sorted(directories, key=lambda p: (p.name.casefold(), p.name)):
        check_cancel()
        result.append(_read_bundle(directory))
    check_cancel()
    return result


def _is_bundle_directory(path):
    """Pasta comum que não é temporário de publicação nem a quarentena."""
    return (not path.is_symlink() and path.is_dir()
            and not (path.name.startswith(".") and ".tmp-" in path.name)
            and path.name != QUARANTINE_DIRNAME)


def _read_bundle(directory):
    manifest = directory / "manifesto.json"
    return _manifest_bundle(directory) if manifest.exists() or manifest.is_symlink() else _legacy_bundle(directory)


_COMPARATORS = {"": operator.eq, ">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}
_FAILURE_TERM = re.compile(r"falhas:(>=|<=|>|<)?([0-9]+)")
_DATE_PREFIX = re.compile(r"\d{4}(-\d{2})?")
_DATE_COMPARISON = re.compile(r"(>=|<=|>|<)?(\d{4}-\d{2}-\d{2})")
_STATUS_TERMS = {"com-manifesto": "ready", "sem-manifesto": "legacy", "incompleto": "incomplete", "invalido": "invalid"}


def _searchable(value):
    return "".join(c for c in unicodedata.normalize("NFD", value.casefold())
                   if unicodedata.category(c) != "Mn")


def _local_date(value):
    try:
        parsed = date.fromisoformat((value or "")[:10])
    except (ValueError, TypeError):
        return ""
    return f"{parsed.day:02d}/{parsed.month:02d}/{parsed.year:04d}"


def _file_matches(file, value):
    return file is None if value == "?" else file is not None and value in _searchable(file.name)


def _language_matches(bundle, value):
    source_code = bundle.source_language or ""
    target_code = bundle.target_language or ""
    return (not source_code and not target_code) if value == "?" else value in (
        _searchable(source_code), _searchable(target_code))


def _status_matches(bundle, value):
    return _STATUS_TERMS.get(value) == bundle.status if value in _STATUS_TERMS else False


def _date_prefix_matches(raw, value):
    """`data:AAAA` ou `data:AAAA-MM` válido e início da data do pacote."""
    try:
        date.fromisoformat(value + ("-01-01" if len(value) == 4 else "-01"))
    except ValueError:
        return False
    return raw.startswith(value)


def _date_comparison_matches(actual, value):
    """`data:[>|>=|<|<=]AAAA-MM-DD` contra a data do pacote."""
    match = _DATE_COMPARISON.fullmatch(value)
    if not match or actual is None:
        return False
    try:
        requested = date.fromisoformat(match.group(2))
    except ValueError:
        return False
    return _COMPARATORS[match.group(1) or ""](actual, requested)


def _date_matches(bundle, value):
    raw = (bundle.created_at or "")[:10]
    try:
        actual = date.fromisoformat(raw)
    except (ValueError, TypeError):
        actual = None
    if value == "?":
        return actual is None
    if actual is not None and _DATE_PREFIX.fullmatch(value):
        return _date_prefix_matches(raw, value)
    return _date_comparison_matches(actual, value)


def _metadata_matcher(attribute):
    """Igualdade exata (sem acento e caixa) com origem, destino ou motor."""
    def matches(bundle, value):
        actual = getattr(bundle, attribute) or ""
        return not actual if value == "?" else _searchable(actual) == value
    return matches


_FIELD_MATCHERS = {
    "nome": lambda bundle, value: value in _searchable(bundle.directory.name),
    "original": lambda bundle, value: _file_matches(bundle.original, value),
    "traduzido": lambda bundle, value: _file_matches(bundle.translated, value),
    "idioma": _language_matches,
    "situacao": _status_matches,
    "data": _date_matches,
    "origem": _metadata_matcher("source_language"),
    "destino": _metadata_matcher("target_language"),
    "motor": _metadata_matcher("provider"),
}


def _structured_match(bundle, term):
    field, _, value = term.partition(":")
    return _FIELD_MATCHERS[field](bundle, value)


def _is_structured(term):
    field, separator, value = term.partition(":")
    return field in _FIELD_MATCHERS and bool(separator) and bool(value)


def _failure_conditions(terms):
    """(comparação, número sem zeros à esquerda) de cada `falhas:N` da busca."""
    return [(_COMPARATORS[match.group(1) or ""], match.group(2).lstrip("0") or "0")
            for term in terms if (match := _FAILURE_TERM.fullmatch(term))]


@dataclass(frozen=True)
class _SearchQuery:
    structured: list
    failure_conditions: list
    unknown_failures: bool
    terms: list


def _parse_query(query):
    terms = _searchable(query).split()
    unknown_failures = "falhas:?" in terms
    conditions = _failure_conditions(terms)
    terms = [term for term in terms if term != "falhas:?" and not _FAILURE_TERM.fullmatch(term)]
    structured = [term for term in terms if _is_structured(term)]
    return _SearchQuery(structured, conditions, unknown_failures, [term for term in terms if term not in structured])


def _facet_matches(actual, wanted):
    return wanted is None or (actual or "") == wanted


def _failure_facet_matches(failed, failures):
    return (failures is None or
            (failures == "unknown" and failed is None) or
            (failures == "with" and failed is not None and failed > 0) or
            (failures == "without" and failed == 0))


def _facets_match(bundle, status, source, target, provider, failures):
    return ((status is None or bundle.status == status)
            and _facet_matches(bundle.source_language, source)
            and _facet_matches(bundle.target_language, target)
            and _facet_matches(bundle.provider, provider)
            and _failure_facet_matches(bundle.failed_comments, failures))


def _failure_count_matches(failed, conditions):
    """Números comparados como (quantidade de dígitos, dígitos): sem limite de tamanho."""
    if not conditions:
        return True
    if failed is None:
        return False
    text = str(failed)
    return all(compare((len(text), text), (len(value), value)) for compare, value in conditions)


def _search_texts(bundle):
    """Tudo o que o cartão mostra e a busca livre alcança."""
    return (bundle.directory.name, bundle.source_language or "",
            bundle.target_language or "", bundle.provider or "",
            LANGUAGE_NAMES.get(bundle.source_language, ""),
            LANGUAGE_NAMES.get(bundle.target_language, ""),
            LIBRARY_STATUS_LABELS.get(bundle.status, ""),
            (bundle.created_at or "")[:10],
            _local_date(bundle.created_at),
            bundle.original.name if bundle.original is not None else "",
            bundle.translated.name if bundle.translated is not None else "",
            f"Falhas na geração: {bundle.failed_comments}" if bundle.failed_comments is not None else "")


def _free_terms_match(bundle, terms):
    if not terms:
        return True
    texts = _search_texts(bundle)
    return all(any(term in _searchable(value) for value in texts) for term in terms)


def _bundle_matches(bundle, query, status, source, target, provider, failures):
    return (all(_structured_match(bundle, term) for term in query.structured)
            and _facets_match(bundle, status, source, target, provider, failures)
            and _failure_count_matches(bundle.failed_comments, query.failure_conditions)
            and (not query.unknown_failures or bundle.failed_comments is None)
            and _free_terms_match(bundle, query.terms))


def search_bundles(bundles, query="", status=None, *, source=None, target=None, provider=None, failures=None):
    """Filtra pelo nome da pasta, idioma ou motor, preservando a ordem recebida."""
    if failures not in (None, "with", "without", "unknown"):
        raise ValueError("filtro de falhas desconhecido")
    parsed = _parse_query(query)
    return [bundle for bundle in bundles
            if _bundle_matches(bundle, parsed, status, source, target, provider, failures)]


def sort_bundles(bundles, order="name"):
    """Ordena por nome ou instante; datas ausentes permanecem no fim."""
    if order not in ("name", "recent", "oldest", "failures_asc", "failures_desc"):
        raise ValueError("ordenação desconhecida")
    items = sorted(bundles, key=lambda item: (item.directory.name.casefold(), item.directory.name))
    if order == "name":
        return items
    if order in ("failures_asc", "failures_desc"):
        return sorted(items, key=lambda item: (
            item.failed_comments is None,
            -(item.failed_comments or 0) if order == "failures_desc" else (item.failed_comments or 0),
        ))

    def sort_key(item):
        try:
            date = datetime.fromisoformat(item.created_at)
            if date.tzinfo is None:
                raise ValueError("data sem fuso")
            seconds = (date.astimezone(timezone.utc) - datetime(1970, 1, 1, tzinfo=timezone.utc)).total_seconds()
            return False, -seconds if order == "recent" else seconds
        except (ValueError, TypeError, OverflowError):
            return True, 0

    return sorted(items, key=sort_key)


def review_percentage(verified, total):
    """Arredonda para baixo para não indicar 100% antes da conclusão."""
    return verified * 100 // total if total else 0


def bundle_summary(bundle):
    """Resumo local sem caminhos absolutos, conteúdo ou hashes."""
    failure_text = str(bundle.failed_comments) if bundle.failed_comments is not None else "Não informado"
    return "\n".join((
        f"Pacote: {bundle.directory.name}",
        f"Situação: {LIBRARY_STATUS_LABELS.get(bundle.status, 'Desconhecida')}",
        f"Origem: {bundle.source_language or 'Não informado'}",
        f"Destino: {bundle.target_language or 'Não informado'}",
        f"Motor da execução: {bundle.provider or 'Não informado'}",
        f"Data: {bundle.created_at or 'Não informado'}",
        f"Falhas na geração: {failure_text}",
    ))
