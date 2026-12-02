"""Identidades dos itens contados numa fotografia da sessão de revisão."""

import hashlib
import json


def session_identity_hashes(cursor, ids):
    """Obtém hashes dos IDs na ordem informada; recusa uma fotografia incompleta."""
    identities = {}
    for start in range(0, len(ids), 400):
        chunk = ids[start:start + 400]
        placeholders = ",".join("?" for _ in chunk)
        rows = cursor.execute(
            f"SELECT id, original_comment, source_language, target_language FROM comments WHERE id IN ({placeholders})",
            chunk,
        ).fetchall()
        for row_id, original, source, target in rows:
            encoded = json.dumps([original, source, target], ensure_ascii=True, separators=(",", ":")).encode("ascii")
            identities[row_id] = hashlib.sha256(encoded).hexdigest()
    if len(identities) != len(ids):
        raise ValueError("Há itens da sessão que não existem mais no banco.")
    return [identities[item] for item in ids]
