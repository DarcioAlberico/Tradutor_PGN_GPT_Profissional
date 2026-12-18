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


def _verificar_e(acao):
    """Verifica de verdade e depois executa `acao(pasta)`, como outra
    instancia mexendo na pasta entre a verificacao e o bloqueio."""
    real = translation_library.verify_bundle

    def verificar(pasta, *, should_cancel=None):
        resultado = real(pasta, should_cancel=should_cancel)
        acao(pasta)
        return resultado

    return verificar


def test_recover_rechecks_age_under_the_lock(tmp_path):
    root = tmp_path / "biblioteca"
    now = time.time()
    pasta, _base = _pacote_interrompido(tmp_path, root, now)
    tocar = _verificar_e(lambda p: os.utime(p, (now, now)))
    with patch.object(staging_maintenance, "verify_bundle", side_effect=tocar):
        acoes = staging_maintenance.recover_verified_staging(root, now=now)
    assert [(a.name, a.outcome, a.destination) for a in acoes] == [(pasta.name, "unavailable", None)]
    assert pasta.exists() and translation_library.list_bundles(root) == []


def test_recover_reports_a_folder_that_cannot_be_moved(tmp_path):
    root = tmp_path / "biblioteca"
    now = time.time()
    pasta, _base = _pacote_interrompido(tmp_path, root, now)
    with patch.object(staging_maintenance.os, "replace", side_effect=PermissionError("em uso")):
        acoes = staging_maintenance.recover_verified_staging(root, now=now)
    assert [(a.name, a.outcome, a.destination) for a in acoes] == [(pasta.name, "failed", None)]
    assert pasta.exists()


@pytest.mark.parametrize("onde", ["verificacao", "bloqueio_thread", "bloqueio_arquivo"])
def test_recover_cancel_anywhere_raises_and_publishes_nothing(tmp_path, onde):
    from tradutor_pgn.settings import SettingsLockCanceled
    from tradutor_pgn.translation_output import _PublicationCanceled
    root = tmp_path / "biblioteca"
    now = time.time()
    pasta, _base = _pacote_interrompido(tmp_path, root, now)
    alvos = {
        "verificacao": ("verify_bundle", {"return_value": translation_library.IntegrityResult("canceled")}),
        "bloqueio_thread": ("_publication_thread_lock", {"side_effect": _PublicationCanceled()}),
        "bloqueio_arquivo": ("_settings_lock_handle", {"side_effect": SettingsLockCanceled()}),
    }
    nome, kwargs = alvos[onde]
    with patch.object(staging_maintenance, nome, **kwargs), \
         pytest.raises(translation_library.StagingInspectionCanceled):
        staging_maintenance.recover_verified_staging(root, now=now)
    assert pasta.exists() and translation_library.list_bundles(root) == []


def test_recover_cancel_between_folders_keeps_the_rest(tmp_path):
    root = tmp_path / "biblioteca"
    now = time.time()
    adulterada, base = _pacote_interrompido(tmp_path, root, now, "aaa")
    (adulterada / f"{base}.pgn").write_bytes(b"adulterado")
    _envelhecer(adulterada, now - 10)
    integra, _ = _pacote_interrompido(tmp_path, root, now, "bbb")
    verificadas = []
    marcar = _verificar_e(verificadas.append)
    with patch.object(staging_maintenance, "verify_bundle", side_effect=marcar), \
         pytest.raises(translation_library.StagingInspectionCanceled):
        staging_maintenance.recover_verified_staging(root, now=now, should_cancel=lambda: bool(verificadas))
    assert verificadas == [adulterada]
    assert adulterada.exists() and integra.exists()


def _temporario_antigo(root, nome, now):
    pasta = root / nome
    pasta.mkdir(parents=True)
    (pasta / "x.pgn").write_bytes(b"dados")
    _envelhecer(pasta, now)
    return pasta


def _carimbo(now):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def test_quarantine_rechecks_age_under_the_lock(tmp_path):
    now = time.time()
    pasta = _temporario_antigo(tmp_path, ".velho.tmp-1", now)
    real = staging_maintenance._settings_lock_handle

    def bloquear_e_tocar(*args, **kwargs):
        os.utime(pasta, (now, now))
        return real(*args, **kwargs)

    with patch.object(staging_maintenance, "_settings_lock_handle", side_effect=bloquear_e_tocar):
        acoes = staging_maintenance.quarantine_old_staging(tmp_path, now=now)
    assert [(a.name, a.outcome, a.destination) for a in acoes] == [(pasta.name, "unavailable", None)]
    assert pasta.exists()


def test_quarantine_never_overwrites_an_existing_destination(tmp_path):
    now = time.time()
    pasta = _temporario_antigo(tmp_path, ".velho.tmp-1", now)
    ocupado = tmp_path / translation_library.QUARANTINE_DIRNAME / _carimbo(now) / pasta.name
    ocupado.mkdir(parents=True)
    # Pasta vazia: no POSIX o os.replace a substituiria sem erro; nao pode nem ser tentado.
    with patch.object(staging_maintenance.os, "replace", wraps=os.replace) as substituir:
        acoes = staging_maintenance.quarantine_old_staging(tmp_path, now=now)
    assert [(a.name, a.outcome, a.destination) for a in acoes] == [(pasta.name, "failed", None)]
    substituir.assert_not_called()
    assert pasta.exists() and ocupado.is_dir()


def test_quarantine_reports_a_folder_in_use_and_moves_the_others(tmp_path):
    now = time.time()
    preso = _temporario_antigo(tmp_path, ".b-preso.tmp-1", now)
    _envelhecer(preso, now - 10)
    livre = _temporario_antigo(tmp_path, ".a-livre.tmp-1", now)
    real = os.replace

    def substituir(origem, destino):
        if os.path.basename(origem) == preso.name:
            raise PermissionError("em uso")
        return real(origem, destino)

    with patch.object(staging_maintenance.os, "replace", side_effect=substituir):
        acoes = staging_maintenance.quarantine_old_staging(tmp_path, now=now)
    carimbo = _carimbo(now)
    assert [(a.name, a.outcome, a.destination) for a in acoes] == [
        (preso.name, "failed", None),
        (livre.name, "quarantined", f"{translation_library.QUARANTINE_DIRNAME}/{carimbo}/{livre.name}"),
    ]
    assert preso.exists() and not livre.exists()


@pytest.mark.parametrize("onde", ["bloqueio_thread", "bloqueio_arquivo"])
def test_quarantine_cancel_while_locking_moves_nothing(tmp_path, onde):
    from tradutor_pgn.settings import SettingsLockCanceled
    from tradutor_pgn.translation_output import _PublicationCanceled
    now = time.time()
    pasta = _temporario_antigo(tmp_path, ".velho.tmp-1", now)
    nome, erro = {"bloqueio_thread": ("_publication_thread_lock", _PublicationCanceled()),
                  "bloqueio_arquivo": ("_settings_lock_handle", SettingsLockCanceled())}[onde]
    with patch.object(staging_maintenance, nome, side_effect=erro), \
         pytest.raises(translation_library.StagingInspectionCanceled):
        staging_maintenance.quarantine_old_staging(tmp_path, now=now)
    assert pasta.exists()


def test_quarantine_cancel_between_folders_keeps_the_rest(tmp_path):
    now = time.time()
    primeira = _temporario_antigo(tmp_path, ".b.tmp-1", now)
    _envelhecer(primeira, now - 10)
    segunda = _temporario_antigo(tmp_path, ".a.tmp-1", now)
    movidas = []
    real = os.replace

    def substituir(origem, destino):
        real(origem, destino)
        movidas.append(origem)

    with patch.object(staging_maintenance.os, "replace", side_effect=substituir), \
         pytest.raises(translation_library.StagingInspectionCanceled):
        staging_maintenance.quarantine_old_staging(tmp_path, now=now, should_cancel=lambda: bool(movidas))
    assert not primeira.exists() and segunda.exists()


def test_action_report_counts_each_outcome_and_bounds_the_list():
    Acao = staging_maintenance.StagingAction
    acoes = ([Acao(f".p{n}.tmp-1", "recovered", f"p{n}") for n in range(22)]
             + [Acao(".s.tmp-1", "skipped"), Acao(".u.tmp-1", "unavailable"), Acao(".f.tmp-1", "failed")])
    linhas = staging_maintenance.format_staging_actions(acoes, kind="recover").splitlines()
    assert linhas[:5] == [
        "Recuperação de temporários verificados:",
        "• 22 publicada(s) como pacote",
        "• 1 sem manifesto conferido (mantida(s) no lugar)",
        "• 1 alterada(s) ou removida(s) por outra instância",
        "• 1 não puderam ser movidas (em uso ou sem permissão)",
    ]
    assert linhas[5:25] == [f"  .p{n}.tmp-1 → p{n}" for n in range(20)]
    assert linhas[25:] == ["  … e outras 5.", "Hashes coincidentes não autenticam a procedência do manifesto."]


def test_quarantine_report_has_its_own_title_and_omits_actions_without_destination():
    Acao = staging_maintenance.StagingAction
    acoes = (Acao(".a\r\n.tmp-1", "quarantined", "q/.a.tmp-1"), Acao(".b.tmp-1", "failed"))
    linhas = staging_maintenance.format_staging_actions(acoes, kind="quarantine").splitlines()
    assert linhas == [
        "Temporários movidos para quarentena:",
        f"• 1 movida(s) para {translation_library.QUARANTINE_DIRNAME}",
        "• 1 não puderam ser movidas (em uso ou sem permissão)",
        "  .a  .tmp-1 → q/.a.tmp-1",
        "Nada foi apagado: para desfazer, mova a pasta de volta para a biblioteca.",
    ]
