"""Relatório agregado da inspeção de um backup SQLite do glossário."""

from collections import Counter
import json
import re

from .glossary_types import GLOSSARY_RULE_TYPES

MANIFEST_LIMIT = 65536


def backup_manifest(inspection):
    snapshot = inspection.snapshot
    counts = Counter(entry.rule_type for entry in snapshot.entries)
    return {"version": 1, "fingerprint_algorithm": "glossary-logical-sha256-v1",
            "fingerprint": inspection.fingerprint, "catalog_revision": snapshot.catalog_revision,
            "default_scope": snapshot.default_scope, "entry_count": len(snapshot.entries),
            "phase_counts": {name: counts[name] for name in GLOSSARY_RULE_TYPES}}


_MANIFEST_KEYS = {"version", "fingerprint_algorithm", "fingerprint", "catalog_revision",
                  "default_scope", "entry_count", "phase_counts"}


def _is_int_at_least(value, minimum):
    return type(value) is int and value >= minimum


def _valid_manifest_identity(data):
    return (type(data["version"]) is int and data["version"] == 1 and
            data["fingerprint_algorithm"] == "glossary-logical-sha256-v1" and
            isinstance(data["fingerprint"], str) and
            re.fullmatch(r"[0-9a-f]{64}", data["fingerprint"]) is not None)


def _valid_phase_counts(counts, total):
    return (isinstance(counts, dict) and set(counts) == set(GLOSSARY_RULE_TYPES) and
            all(_is_int_at_least(value, 0) for value in counts.values()) and
            sum(counts.values()) == total)


def _validate_manifest(data):
    if not isinstance(data, dict) or set(data) != _MANIFEST_KEYS:
        raise ValueError("Formato de manifesto inválido.")
    if not (_valid_manifest_identity(data) and
            _is_int_at_least(data["catalog_revision"], 1) and
            isinstance(data["default_scope"], str) and
            _is_int_at_least(data["entry_count"], 0) and
            _valid_phase_counts(data["phase_counts"], data["entry_count"])):
        raise ValueError("Conteúdo de manifesto inválido.")
    return data


def write_backup_manifest(path, inspection):
    data = json.dumps(backup_manifest(inspection), ensure_ascii=True, sort_keys=True, indent=2) + "\n"
    if len(data.encode("ascii")) > MANIFEST_LIMIT:
        raise ValueError("Manifesto excede o tamanho permitido.")
    with open(path, "x", encoding="utf-8", newline="\n") as file:
        file.write(data)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Chave duplicada no manifesto.")
        result[key] = value
    return result


def read_backup_manifest(path):
    with open(path, "rb") as file:
        data = file.read(MANIFEST_LIMIT + 1)
    if len(data) > MANIFEST_LIMIT:
        raise ValueError("Manifesto excede o tamanho permitido.")
    try:
        parsed = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ValueError("Não foi possível interpretar o manifesto.") from exc
    return _validate_manifest(parsed)


def compare_backup_manifest(inspection, manifest):
    expected = backup_manifest(inspection)
    _validate_manifest(manifest)
    labels = {"fingerprint": "impressão digital", "catalog_revision": "revisão",
              "default_scope": "escopo padrão", "entry_count": "total de entradas",
              "phase_counts": "contagens por fase"}
    return tuple(label for key, label in labels.items() if expected[key] != manifest[key])


def format_backup_inspection(inspection):
    snapshot = inspection.snapshot
    counts = Counter(entry.rule_type for entry in snapshot.entries)
    kinds = ", ".join(f"{key}: {value}" for key, value in sorted(counts.items())) or "nenhuma"
    return (f"Backup SQLite validado: {len(snapshot.entries)} entrada(s).\n"
            f"Revisão do catálogo: {snapshot.catalog_revision}.\n"
            f"Escopo padrão: {snapshot.default_scope or 'global'}.\n"
            f"Fases: {kinds}.\n"
            f"Impressão digital lógica SHA-256 (v1): {inspection.fingerprint}\n\n"
            "A impressão inclui esquema, entradas e metadados da cópia validada. "
            "Ela não é o hash dos bytes do arquivo nem autentica sua origem. "
            "Compare com um registro anterior confiável para identificar mudanças; "
            "a inspeção não garante restauração futura.")
