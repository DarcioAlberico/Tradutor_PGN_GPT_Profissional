"""Recuperação e quarentena dos temporários de publicação (RG-000B).

A publicação de um pacote (`translation_output.publish_translation_bundle`)
prepara original, tradução e manifesto numa pasta `.<nome>.tmp-*` e só a
renomeia para o nome final sob o bloqueio de publicação. Um encerramento
abrupto entre o manifesto e a troca deixa essa pasta para trás — completa, mas
invisível à Biblioteca. Este módulo oferece as duas saídas que faltavam,
ambas por ação explícita do usuário e nunca apagando nada:

- **recuperar**: uma pasta antiga cujos hashes conferem com o manifesto é
  publicada com um nome livre, pelo mesmo bloqueio da publicação normal;
- **quarentena**: as demais pastas antigas são MOVIDAS para
  `.temporarios-descartados/<data UTC>/`, dentro da própria biblioteca. É
  reversível (mover de volta) e o usuário decide quando apagar.

O que não garante, dito inteiro: a idade da pasta não prova abandono; uma
tradução de outra instância que esteja escrevendo numa pasta com mais de 24 h
pode perder a publicação (o pacote recuperado continua íntegro, e no Windows
uma pasta com arquivo aberto não é movida). Hashes coincidentes não
autenticam a procedência do manifesto.
"""

from __future__ import annotations

import os
import stat
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .settings import SettingsLockCanceled, _settings_lock_handle
from .translation_library import (
    QUARANTINE_DIRNAME,
    StagingInspectionCanceled,
    _STAGING_NAME,
    inspect_staging_directories,
    verify_bundle,
)
from .translation_output import _PublicationCanceled, _publication_thread_lock

DEFAULT_MIN_AGE_SECONDS = 86400


@dataclass(frozen=True)
class StagingAction:
    name: str
    outcome: str  # recovered | quarantined | skipped | unavailable | failed
    destination: str | None = None


def final_name_for_staging(name: str) -> str | None:
    """`.capitulo-pt.tmp-ab12` -> `capitulo-pt`; `None` se o nome não é de
    temporário de publicação."""
    if not _STAGING_NAME.fullmatch(name):
        return None
    base = name[1:].rsplit(".tmp-", 1)[0]
    return base or None


def _free_bundle_dir(root: Path, base: str) -> Path:
    indice = 1
    while True:
        candidato = root / (base if indice == 1 else f"{base}-{indice}")
        if not os.path.lexists(candidato):
            return candidato
        indice += 1


def _old_staging_dir(root: Path, name: str, now: float, min_age_seconds: float) -> bool:
    if not _STAGING_NAME.fullmatch(name):
        return False
    try:
        info = (root / name).stat(follow_symlinks=False)
    except OSError:
        return False
    if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        return False
    idade = now - info.st_mtime
    return idade >= 0 and idade >= min_age_seconds


def _rename_translated_pgn(folder: Path, old_base: str, new_base: str) -> None:
    """Se o nome final ganhou sufixo, o PGN traduzido acompanha a pasta,
    como na publicação normal, e o manifesto é regravado."""
    if old_base == new_base:
        return
    import json

    manifesto = folder / "manifesto.json"
    dados = json.loads(manifesto.read_text(encoding="utf-8"))
    traducao = dados["files"]["translation"]["path"]
    stem, ext = os.path.splitext(traducao)
    if stem != old_base:
        return
    novo = f"{new_base}{ext}"
    if os.path.lexists(folder / novo):
        return
    os.replace(folder / traducao, folder / novo)
    dados["files"]["translation"]["path"] = novo
    temporario = folder / ".manifesto.tmp"
    with temporario.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(dados, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    os.replace(temporario, manifesto)


def recover_verified_staging(root, *, now=None, min_age_seconds=DEFAULT_MIN_AGE_SECONDS, should_cancel=None):
    """Publica as pastas temporárias antigas cujo manifesto confere.

    Devolve uma `StagingAction` por pasta antiga examinada. Pastas que não
    conferem ficam onde estão (`skipped`)."""
    root = Path(root)
    now = time.time() if now is None else now
    listagem = inspect_staging_directories(
        root, now=now, min_age_seconds=min_age_seconds, max_entries=10_000, should_cancel=should_cancel
    )
    acoes = []
    for item in listagem.entries:
        if should_cancel is not None and should_cancel():
            raise StagingInspectionCanceled()
        base = final_name_for_staging(item.name)
        if base is not None:
            _recover_one(acoes, root, item.name, base, now, min_age_seconds, should_cancel)
    return tuple(acoes)


def _recover_one(acoes, root, name, base, now, min_age_seconds, should_cancel):
    pasta = root / name
    resultado = verify_bundle(pasta, should_cancel=should_cancel)
    if resultado.status == "canceled":
        raise StagingInspectionCanceled()
    if resultado.status != "verified":
        acoes.append(StagingAction(name, "skipped"))
        return
    try:
        with _publication_thread_lock(should_cancel), _settings_lock_handle(
            str(root / ".publicacao"), should_cancel=should_cancel
        ):
            # Conferido de novo sob o bloqueio: outra instância pode ter
            # publicado ou movido a pasta entre a verificação e aqui.
            if not _old_staging_dir(root, name, now, min_age_seconds):
                acoes.append(StagingAction(name, "unavailable"))
                return
            destino = _free_bundle_dir(root, base)
            _rename_translated_pgn(pasta, base, destino.name)
            os.replace(pasta, destino)
        acoes.append(StagingAction(name, "recovered", destino.name))
    except (_PublicationCanceled, SettingsLockCanceled) as exc:
        raise StagingInspectionCanceled() from exc
    except (OSError, ValueError, KeyError, TypeError):
        acoes.append(StagingAction(name, "failed"))


def quarantine_old_staging(root, *, now=None, min_age_seconds=DEFAULT_MIN_AGE_SECONDS, should_cancel=None):
    """Move as pastas temporárias antigas para `.temporarios-descartados/`.

    Nada é apagado; a subpasta leva a data UTC da operação."""
    root = Path(root)
    now = time.time() if now is None else now
    listagem = inspect_staging_directories(
        root, now=now, min_age_seconds=min_age_seconds, max_entries=10_000, should_cancel=should_cancel
    )
    if not listagem.entries:
        return ()
    carimbo = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lote = root / QUARANTINE_DIRNAME / carimbo
    acoes = []
    try:
        with _publication_thread_lock(should_cancel), _settings_lock_handle(
            str(root / ".publicacao"), should_cancel=should_cancel
        ):
            for item in listagem.entries:
                if should_cancel is not None and should_cancel():
                    raise StagingInspectionCanceled()
                acoes.append(_quarantine_one(root, item.name, lote, carimbo, now, min_age_seconds))
    except (_PublicationCanceled, SettingsLockCanceled) as exc:
        raise StagingInspectionCanceled() from exc
    return tuple(acoes)


def _quarantine_one(root, name, lote, carimbo, now, min_age_seconds):
    if not _old_staging_dir(root, name, now, min_age_seconds):
        return StagingAction(name, "unavailable")
    try:
        lote.mkdir(parents=True, exist_ok=True)
        destino = lote / name
        if os.path.lexists(destino):
            return StagingAction(name, "failed")
        os.replace(root / name, destino)
        return StagingAction(name, "quarantined", f"{QUARANTINE_DIRNAME}/{carimbo}/{name}")
    except OSError:
        return StagingAction(name, "failed")


_OUTCOME_LABELS = {
    "recovered": "publicada(s) como pacote",
    "quarantined": f"movida(s) para {QUARANTINE_DIRNAME}",
    "skipped": "sem manifesto conferido (mantida(s) no lugar)",
    "unavailable": "alterada(s) ou removida(s) por outra instância",
    "failed": "não puderam ser movidas (em uso ou sem permissão)",
}


def _outcome_count_lines(acoes):
    contagem = {}
    for acao in acoes:
        contagem[acao.outcome] = contagem.get(acao.outcome, 0) + 1
    return [f"• {contagem[chave]} {rotulo}" for chave, rotulo in _OUTCOME_LABELS.items() if contagem.get(chave)]


def _destination_lines(acoes):
    linhas = []
    for acao in acoes[:20]:
        if acao.destination:
            nome = acao.name.replace("\r", " ").replace("\n", " ")[:100]
            linhas.append(f"  {nome} → {acao.destination[:120]}")
    return linhas


def format_staging_actions(acoes, *, kind):
    titulo = ("Recuperação de temporários verificados" if kind == "recover"
              else "Temporários movidos para quarentena")
    linhas = [f"{titulo}:", *_outcome_count_lines(acoes), *_destination_lines(acoes)]
    if len(acoes) > 20:
        linhas.append(f"  … e outras {len(acoes) - 20}.")
    if not acoes:
        linhas.append("Nenhuma pasta temporária antiga encontrada.")
    if kind == "recover":
        linhas.append("Hashes coincidentes não autenticam a procedência do manifesto.")
    else:
        linhas.append("Nada foi apagado: para desfazer, mova a pasta de volta para a biblioteca.")
    return "\n".join(linhas)
