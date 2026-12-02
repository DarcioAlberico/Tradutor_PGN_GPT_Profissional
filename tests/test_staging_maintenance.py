"""RG-000B: recuperar temporários verificados e pôr os demais em quarentena."""

import os
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from tradutor_pgn import staging_maintenance, translation_library
from tradutor_pgn.translation_output import publish_translation_bundle

ANTIGO = 100000


def _envelhecer(path, now):
    os.utime(path, (now - ANTIGO, now - ANTIGO))


def _pacote_interrompido(tmp_path, root, now, nome="livro"):
    """Um pacote completo que parou antes da troca de nome (crash entre o
    manifesto e o `os.replace`)."""
    source = tmp_path / f"{nome}.pgn"
    source.write_bytes(b"original " + nome.encode())

    def generate(path):
        with open(path, "wb") as stream:
            stream.write(b"traduzido " + nome.encode())
        return True

    publicado = publish_translation_bundle(str(source), "pt", str(root), generate)
    assert publicado.status == "published"
    base = os.path.basename(publicado.bundle_dir)
    pasta = root / f".{base}.tmp-crash01"
    os.replace(publicado.bundle_dir, pasta)
    _envelhecer(pasta, now)
    return pasta, base


def test_final_name_comes_from_the_staging_name():
    assert staging_maintenance.final_name_for_staging(".livro-BR.tmp-ab12") == "livro-BR"
    assert staging_maintenance.final_name_for_staging(".a.b.tmp-x.tmp-y") == "a.b.tmp-x"
    assert staging_maintenance.final_name_for_staging("livro-BR") is None
    assert staging_maintenance.final_name_for_staging(".x.tmp-") is None


def test_a_verified_staging_folder_is_published_and_listed(tmp_path):
    root = tmp_path / "biblioteca"
    now = time.time()
    pasta, base = _pacote_interrompido(tmp_path, root, now)
    acoes = staging_maintenance.recover_verified_staging(root, now=now)
    assert [(a.name, a.outcome, a.destination) for a in acoes] == [(pasta.name, "recovered", base)]
    assert not pasta.exists()
    pacotes = translation_library.list_bundles(root)
    assert [(p.directory.name, p.status) for p in pacotes] == [(base, "ready")]
    assert translation_library.verify_bundle(root / base).status == "verified"


def test_a_taken_name_gets_a_suffix_and_the_translation_follows(tmp_path):
    root = tmp_path / "biblioteca"
    now = time.time()
    pasta, base = _pacote_interrompido(tmp_path, root, now)
    (root / base).mkdir()
    acoes = staging_maintenance.recover_verified_staging(root, now=now)
    assert acoes[0].destination == f"{base}-2"
    novo = root / f"{base}-2"
    assert (novo / f"{base}-2.pgn").exists()
    assert translation_library.verify_bundle(novo).status == "verified"


def test_mismatched_recent_or_unmanifested_folders_stay_put(tmp_path):
    root = tmp_path / "biblioteca"
    now = time.time()
    alterado, base = _pacote_interrompido(tmp_path, root, now)
    (alterado / f"{base}.pgn").write_bytes(b"adulterado")
    _envelhecer(alterado, now)
    recente, _ = _pacote_interrompido(tmp_path, root, now, "outro")
    os.utime(recente, (now, now))
    sem_manifesto = root / ".parcial.tmp-x"
    sem_manifesto.mkdir()
    (sem_manifesto / "parcial.pgn").write_bytes(b"meio")
    _envelhecer(sem_manifesto, now)

    acoes = staging_maintenance.recover_verified_staging(root, now=now)
    assert sorted((a.name, a.outcome) for a in acoes) == sorted(
        [(alterado.name, "skipped"), (sem_manifesto.name, "skipped")]
    )
    for pasta in (alterado, recente, sem_manifesto):
        assert pasta.exists()
    assert translation_library.list_bundles(root) == []


def test_quarantine_moves_only_old_folders_and_deletes_nothing(tmp_path):
    root = tmp_path / "biblioteca"
    root.mkdir()
    now = time.time()
    velho = root / ".velho.tmp-1"
    velho.mkdir()
    (velho / "velho.pgn").write_bytes(b"dados")
    _envelhecer(velho, now)
    novo = root / ".novo.tmp-1"
    novo.mkdir()
    acoes = staging_maintenance.quarantine_old_staging(root, now=now)
    assert [(a.name, a.outcome) for a in acoes] == [(velho.name, "quarantined")]
    destino = root / acoes[0].destination
    assert (destino / "velho.pgn").read_bytes() == b"dados"
    assert not velho.exists() and novo.exists()
    assert translation_library.list_bundles(root) == [], "a quarentena nunca aparece como pacote"
    assert translation_library.inspect_staging_directories(root, now=now).total == 0


def test_quarantine_without_old_folders_creates_nothing(tmp_path):
    assert staging_maintenance.quarantine_old_staging(tmp_path) == ()
    assert not (tmp_path / translation_library.QUARANTINE_DIRNAME).exists()


def test_cancel_before_starting_raises(tmp_path):
    with pytest.raises(translation_library.StagingInspectionCanceled):
        staging_maintenance.recover_verified_staging(tmp_path, should_cancel=lambda: True)
    with pytest.raises(translation_library.StagingInspectionCanceled):
        staging_maintenance.quarantine_old_staging(tmp_path, should_cancel=lambda: True)


def test_reports_say_nothing_was_deleted():
    acoes = (staging_maintenance.StagingAction(".a.tmp-1", "quarantined", ".temporarios-descartados/x/.a.tmp-1"),)
    texto = staging_maintenance.format_staging_actions(acoes, kind="quarantine")
    assert "Nada foi apagado" in texto
    texto = staging_maintenance.format_staging_actions((), kind="recover")
    assert "Nenhuma pasta" in texto
    assert "procedência" in texto


def test_the_window_asks_before_moving_anything(tmp_path):
    from tradutor_pgn import translation_library_window
    from tradutor_pgn.translation_library_window import TranslationLibraryWindow

    window = SimpleNamespace(closed=False, root_path=tmp_path, win=None, refresh=Mock())
    window._run_staging_maintenance = lambda kind: TranslationLibraryWindow._run_staging_maintenance(window, kind)
    with patch.object(translation_library_window.messagebox, "askyesno", return_value=False), \
         patch("tradutor_pgn.translation_library_window.run_with_progress") as run:
        TranslationLibraryWindow.quarantine_staging(window)
    run.assert_not_called()

    def executar(_parent, _title, work, *, on_success, **_kwargs):
        on_success(work(SimpleNamespace(cancelado=lambda: False)))

    now = time.time()
    pasta, _base = _pacote_interrompido(tmp_path, tmp_path / "bib", now)
    window.root_path = tmp_path / "bib"
    with patch.object(translation_library_window.messagebox, "askyesno", return_value=True), \
         patch("tradutor_pgn.translation_library_window.run_with_progress", side_effect=executar), \
         patch("tradutor_pgn.translation_library_window.show_selectable_report") as relatorio:
        TranslationLibraryWindow.recover_staging(window)
    assert "publicada" in relatorio.call_args.args[2]
    window.refresh.assert_called_once()
    assert not pasta.exists()


def test_the_palette_offers_both_actions():
    from tradutor_pgn import command_palette

    library = Mock()
    library.loading = library.verifying = library._batch_verifying = library.loading_progress = False
    library.page_index, library.page_count = 0, 1
    library._load_cancel.is_set.return_value = False
    ids = {c.id: c for c in command_palette.library_commands(library)}
    assert ids["staging_recover"].action == "recover_staging"
    assert ids["staging_quarantine"].action == "quarantine_staging"
    assert ids["staging_quarantine"].reason is None
