"""Relatório determinístico da fotografia de prévia, sem afirmar uma gravação."""

import hashlib
import json


def _entry(entry, *, stable=False):
    data = {
        "original": entry.original_text,
        "substituicao": entry.replacement_text,
        "tipo": entry.rule_type,
        "escopo": entry.scope,
        "prioridade": entry.priority,
    }
    if stable:
        data["id_catalogo"] = entry.stable_id
        data["revisao"] = entry.revision
        data["posicao"] = entry.position
    return data


def import_preview_report(preview):
    """Retorna JSON versionado, com hash do conteúdo e sem IDs temporários."""
    counts = {status: 0 for status in ("new", "duplicate", "conflict", "invalid")}
    rows = []
    for row in preview.rows:
        counts[row.status] += 1
        rows.append({
            "indice_entrada": row.line_number,
            "situacao": row.status,
            "origem": list(row.source),
            "entrada": _entry(row.entry) if row.entry is not None else None,
            "mensagem": row.message,
            "referencias": [
                {"origem": ref.origin, "indice_entrada": ref.line_number,
                 "entrada": _entry(ref.entry, stable=ref.origin == "catalog")}
                for ref in row.references
            ],
            "referencias_omitidas": row.references_omitted,
        })
    payload = {"versao": 1, "tipo": "previa", "revisao_catalogo": preview.catalog_revision,
               "contagens": counts, "linhas": rows}
    canonical = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    payload["id_previa_sha256"] = hashlib.sha256(canonical.encode("ascii")).hexdigest()
    return json.dumps(payload, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False) + "\n"


def import_result_report(result, operation_id):
    """Relata uma operação concluída; o identificador é criado pelo chamador."""
    payload = {"versao": 1, "tipo": "importacao_concluida", "id_operacao": operation_id,
               "revisao_resultante": result.snapshot.catalog_revision,
               "inseridas": result.inserted_count, "espelho_pendente": result.mirror_pending,
               "aviso": result.warning, "previa": json.loads(import_preview_report(result.preview))}
    return json.dumps(payload, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False) + "\n"


def write_import_report(path, report):
    """Escreve o relatório somente em arquivo novo, sem substituir dados."""
    with open(path, "x", encoding="utf-8", newline="\n") as stream:
        stream.write(report)
