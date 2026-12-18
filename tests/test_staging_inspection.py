import os
import time
import stat
import weakref
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from tradutor_pgn import translation_library


def test_old_staging_directories_are_listed_without_modification(tmp_path):
    old = tmp_path / ".livro-BR.tmp-abc123"
    fresh = tmp_path / ".outro.tmp-abc123"
    unrelated = tmp_path / "livro-BR"
    for path in (old, fresh, unrelated):
        path.mkdir()
    (old / "original.pgn").write_text("dados", encoding="utf8")
    now = time.time()
    os.utime(old, (now - 100000, now - 100000))
    before = (old / "original.pgn").read_bytes()
    result = translation_library.inspect_staging_directories(tmp_path, now=now)
    assert result.total == 1
    assert result.recent_count == 1
    assert result.entries[0].name == old.name
    assert (old / "original.pgn").read_bytes() == before


def test_report_explains_recent_temporary_folders_without_deleting_them(tmp_path):
    folder = tmp_path / ".obra.tmp-recent"
    folder.mkdir()
    now = time.time()
    os.utime(folder, (now - 10, now - 10))
    result = translation_library.inspect_staging_directories(tmp_path, now=now)
    assert result.total == 0 and result.recent_count == 1
    assert "1" in translation_library.format_staging_inspection(result)
    assert "recent" in translation_library.format_staging_inspection(result).lower()
    assert folder.is_dir()


def test_inspection_limits_examples_and_ignores_future_directories(tmp_path):
    now = time.time()
    for index in range(3):
        path = tmp_path / f".obra{index}.tmp-abcdef"
        path.mkdir()
        stamp = now - 100000 - index
        os.utime(path, (stamp, stamp))
    future = tmp_path / ".futuro.tmp-abcdef"
    future.mkdir()
    os.utime(future, (now + 100, now + 100))
    result = translation_library.inspect_staging_directories(tmp_path, now=now, max_entries=2)
    assert result.total == 3 and len(result.entries) == 2
    assert result.future_count == 1
    assert result.entries[0].name == ".obra2.tmp-abcdef"
    assert "data futura" in translation_library.format_staging_inspection(result)


def test_inspection_keeps_only_bounded_examples_in_memory(tmp_path):
    retained = weakref.WeakSet()
    real_entry = translation_library.StagingEntry
    def track_entry(*args):
        entry = real_entry(*args)
        retained.add(entry)
        assert len(retained) <= 4
        return entry
    items = [SimpleNamespace(name=f".obra{i:03}.tmp-id", stat=Mock(return_value=
             SimpleNamespace(st_mode=stat.S_IFDIR, st_mtime=i))) for i in range(100)]
    iterator = Mock()
    iterator.__enter__ = Mock(return_value=iter(reversed(items)))
    iterator.__exit__ = Mock(return_value=False)
    with patch.object(translation_library.os, "scandir", return_value=iterator), \
         patch.object(translation_library, "StagingEntry", side_effect=track_entry):
        result = translation_library.inspect_staging_directories(tmp_path, now=100000, max_entries=3)
    assert result.total == 100
    assert [entry.name for entry in result.entries] == [f".obra{i:03}.tmp-id" for i in range(3)]


def test_inspection_orders_equal_ages_by_name_and_supports_no_examples(tmp_path):
    for name in (".z.tmp-id", ".b.tmp-id", ".A.tmp-id"):
        path = tmp_path / name
        path.mkdir()
        os.utime(path, (1, 1))
    result = translation_library.inspect_staging_directories(tmp_path, now=100000, max_entries=2)
    assert result.total == 3
    assert [entry.name for entry in result.entries] == [".A.tmp-id", ".b.tmp-id"]
    no_examples = translation_library.inspect_staging_directories(tmp_path, now=100000, max_entries=0)
    assert no_examples.total == 3 and no_examples.entries == ()


def test_inspection_can_be_cancelled(tmp_path):
    (tmp_path / ".obra.tmp-abcdef").mkdir()
    with pytest.raises(translation_library.StagingInspectionCanceled):
        translation_library.inspect_staging_directories(tmp_path, should_cancel=lambda: True)


def test_disappearing_candidate_does_not_report_complete_empty_scan(tmp_path):
    item = SimpleNamespace(name=".obra.tmp-abcdef", stat=Mock(side_effect=FileNotFoundError("mudou")))
    iterator = Mock()
    iterator.__enter__ = Mock(return_value=iter([item]))
    iterator.__exit__ = Mock(return_value=False)
    with patch("tradutor_pgn.translation_library.os.scandir", return_value=iterator):
        with pytest.raises(FileNotFoundError):
            translation_library.inspect_staging_directories(tmp_path)


def test_report_explains_uncertainty_and_limits_examples():
    result = translation_library.StagingInspection(2, (translation_library.StagingEntry(".obra.tmp-abc", 90000),))
    report = translation_library.format_staging_inspection(result)
    assert "2" in report and ".obra.tmp-abc" in report
    assert "ativa" in report.lower() and "não" in report.lower()
    assert "1" in report


def test_report_uses_the_configured_age_threshold():
    result = translation_library.StagingInspection(0, (), min_age_seconds=3600)
    assert "1 hora" in translation_library.format_staging_inspection(result)


@pytest.mark.parametrize("threshold", [-1, float("nan"), float("inf")])
def test_invalid_age_threshold_is_rejected(tmp_path, threshold):
    with pytest.raises(ValueError):
        translation_library.inspect_staging_directories(tmp_path, min_age_seconds=threshold)


def test_library_action_reports_the_inspection_result(tmp_path):
    from tradutor_pgn.translation_library_window import TranslationLibraryWindow
    window = SimpleNamespace(closed=False, root_path=tmp_path, win=object())
    result = translation_library.StagingInspection(0, ())
    def run(_parent, _title, work, on_success=None, **_kwargs):
        on_success(work(SimpleNamespace(cancelado=lambda: False)))
    with patch("tradutor_pgn.translation_library_window.run_with_progress", side_effect=run), \
         patch("tradutor_pgn.translation_library_window.inspect_staging_directories", return_value=result), \
         patch("tradutor_pgn.translation_library_window.messagebox.showinfo") as dialog:
        TranslationLibraryWindow.inspect_staging(window)
    assert "0" in dialog.call_args.args[1]
    assert "ativa" in dialog.call_args.args[1].lower()


def test_reparse_points_are_not_reported_as_temporary_folders(tmp_path):
    fake_info = SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_file_attributes=0x400, st_mtime=0)
    item = SimpleNamespace(name=".obra.tmp-abcdef", stat=Mock(return_value=fake_info))
    iterator = Mock()
    iterator.__enter__ = Mock(return_value=iter([item]))
    iterator.__exit__ = Mock(return_value=False)
    with patch("tradutor_pgn.translation_library.os.scandir", return_value=iterator):
        assert translation_library.inspect_staging_directories(tmp_path, now=100000).total == 0


def test_staging_details_count_files_without_reading_or_modifying_content(tmp_path):
    folder = tmp_path / ".livro-BR.tmp-abc"
    folder.mkdir()
    original = folder / "livro.pgn"
    original.write_bytes(b"original secreto")
    (folder / "livro-BR.pgn").write_bytes(b"traduzido secreto")
    (folder / "manifesto.json").write_bytes(b"incompleto")
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    result = translation_library.inspect_staging_details(tmp_path, min_age_seconds=0)
    assert result[0].name == folder.name
    assert result[0].pgn_files == 2
    assert result[0].manifest_present is True
    assert result[0].status == "ok"
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
    report = translation_library.format_staging_details(result)
    assert "secreto" not in report
    assert "não comprova" in report.lower()


def test_staging_details_honors_cancellation(tmp_path):
    with pytest.raises(translation_library.StagingInspectionCanceled):
        translation_library.inspect_staging_details(tmp_path, should_cancel=lambda: True)


def test_staging_details_do_not_treat_directories_as_files(tmp_path):
    folder = tmp_path / ".livro.tmp-abc"
    folder.mkdir()
    (folder / "manifesto.json").mkdir()
    (folder / "falso.pgn").mkdir()
    item = translation_library.inspect_staging_details(tmp_path, min_age_seconds=0)[0]
    assert item.status == "ok"
    assert item.pgn_files == 0
    assert item.manifest_present is False
    assert item.other_entries == 2


def test_library_palette_action_displays_staging_details(tmp_path):
    from tradutor_pgn.translation_library_window import TranslationLibraryWindow
    window = SimpleNamespace(closed=False, root_path=tmp_path, win=object())
    def run(_parent, _title, work, on_success=None, **_kwargs):
        on_success(work(SimpleNamespace(cancelado=lambda: False)))
    with patch("tradutor_pgn.translation_library_window.run_with_progress", side_effect=run), \
         patch("tradutor_pgn.translation_library_window.show_selectable_report") as dialog:
        TranslationLibraryWindow.inspect_staging_details(window)
    assert "Nenhuma pasta" in dialog.call_args.args[2]


def test_staging_integrity_can_verify_manifest_without_modifying_files(tmp_path):
    from tradutor_pgn.translation_output import publish_translation_bundle
    source = tmp_path / "livro.pgn"
    source.write_bytes(b"original")
    root = tmp_path / "biblioteca"
    def generate(path):
        with open(path, "wb") as stream:
            stream.write(b"traduzido")
        return True
    published = publish_translation_bundle(str(source), "pt", str(root), generate)
    folder = root / ".livro-BR.tmp-exemplo"
    os.replace(published.bundle_dir, folder)
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    result = translation_library.verify_staging_bundles(root, min_age_seconds=0)
    assert [(item.name, item.status) for item in result] == [(folder.name, "verified")]
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
    (folder / "livro-BR.pgn").write_bytes(b"alterado")
    result = translation_library.verify_staging_bundles(root, min_age_seconds=0)
    assert result[0].status == "mismatch"
    assert "não comprova" in translation_library.format_staging_verification(result).lower()


def test_staging_integrity_without_manifest_is_unavailable(tmp_path):
    folder = tmp_path / ".obra.tmp-teste"
    folder.mkdir()
    (folder / "obra.pgn").write_bytes(b"parcial")
    result = translation_library.verify_staging_bundles(tmp_path, min_age_seconds=0)
    assert result[0].status == "unavailable"
    assert (folder / "obra.pgn").read_bytes() == b"parcial"


def test_staging_integrity_cancellation_discards_partial_results(tmp_path):
    for name in (".a.tmp-test", ".b.tmp-test"):
        (tmp_path / name).mkdir()
    outcomes = [translation_library.IntegrityResult("verified"), translation_library.IntegrityResult("canceled")]
    with patch.object(translation_library, "verify_bundle", side_effect=outcomes):
        with pytest.raises(translation_library.StagingInspectionCanceled):
            translation_library.verify_staging_bundles(tmp_path, min_age_seconds=0)


def test_library_action_displays_staging_integrity_results(tmp_path):
    from tradutor_pgn.translation_library_window import TranslationLibraryWindow
    window = SimpleNamespace(closed=False, root_path=tmp_path, win=object())
    def run(_parent, _title, work, on_success=None, **_kwargs):
        on_success(work(SimpleNamespace(cancelado=lambda: False)))
    with patch("tradutor_pgn.translation_library_window.run_with_progress", side_effect=run), \
         patch("tradutor_pgn.translation_library_window.show_selectable_report") as dialog:
        TranslationLibraryWindow.verify_staging(window)
    assert "Nenhuma pasta" in dialog.call_args.args[2]


def test_recent_staging_listing_includes_recent_folders_without_touching_them(tmp_path):
    folder = tmp_path / ".obra.tmp-recent"
    folder.mkdir()
    (folder / "trabalho.pgn").write_bytes(b"rascunho")
    result = translation_library.inspect_staging_directories(tmp_path, min_age_seconds=0)
    assert result.total == 1 and result.entries[0].name == folder.name
    report = translation_library.format_staging_inspection(result)
    assert "ativa" in report.lower()
    assert (folder / "trabalho.pgn").read_bytes() == b"rascunho"


def test_library_recent_staging_action_uses_zero_age_and_selectable_report(tmp_path):
    from tradutor_pgn.translation_library_window import TranslationLibraryWindow
    window = SimpleNamespace(closed=False, root_path=tmp_path, win=object())
    result = translation_library.StagingInspection(0, (), min_age_seconds=0)
    def run(_parent, _title, work, on_success=None, **_kwargs):
        on_success(work(SimpleNamespace(cancelado=lambda: False)))
    with patch("tradutor_pgn.translation_library_window.run_with_progress", side_effect=run), \
         patch("tradutor_pgn.translation_library_window.inspect_staging_directories", return_value=result) as scan, \
         patch("tradutor_pgn.translation_library_window.show_selectable_report") as report:
        TranslationLibraryWindow.inspect_recent_staging(window)
    assert scan.call_args.kwargs["min_age_seconds"] == 0
    assert "ativa" in report.call_args.args[2].lower()


def test_open_library_folder_rechecks_existence_without_creating_it(tmp_path):
    from tradutor_pgn.translation_library_window import TranslationLibraryWindow
    calls = []
    status = SimpleNamespace(configure=lambda **kwargs: calls.append(kwargs.get("text")))
    root = tmp_path / "biblioteca"
    window = SimpleNamespace(closed=False, root_path=str(root), status_label=status,
                             _open=lambda path: calls.append(path))
    TranslationLibraryWindow.open_library_folder(window)
    assert not root.exists()
    assert calls and "disponível" in calls[-1]
    root.mkdir()
    TranslationLibraryWindow.open_library_folder(window)
    assert calls[-1] == root


def test_reports_can_label_any_age_without_calling_recent_folders_old():
    details = [translation_library.StagingDetail(".a.tmp-x", "ok", 1, False, 0)]
    verified = [translation_library.StagingVerification(".a.tmp-x", "unavailable")]
    for text in (translation_library.format_staging_details(details, include_recent=True),
                 translation_library.format_staging_verification(verified, include_recent=True)):
        assert "qualquer idade" in text.lower()
        assert "não comprova" in text.lower()


def test_library_can_inspect_and_verify_recent_staging(tmp_path):
    from tradutor_pgn.translation_library_window import TranslationLibraryWindow
    window = SimpleNamespace(closed=False, root_path=tmp_path, win=object())
    def run(_parent, _title, work, on_success=None, **_kwargs):
        on_success(work(SimpleNamespace(cancelado=lambda: False)))
    with patch("tradutor_pgn.translation_library_window.run_with_progress", side_effect=run), \
         patch("tradutor_pgn.translation_library_window.inspect_staging_details", return_value=()) as detail, \
         patch("tradutor_pgn.translation_library_window.verify_staging_bundles", return_value=()) as verify, \
         patch("tradutor_pgn.translation_library_window.show_selectable_report") as report:
        TranslationLibraryWindow.inspect_staging_details(window, include_recent=True)
        TranslationLibraryWindow.verify_staging(window, include_recent=True)
    assert detail.call_args.kwargs["min_age_seconds"] == 0
    assert verify.call_args.kwargs["min_age_seconds"] == 0
    assert all("qualquer idade" in call.args[2] for call in report.call_args_list)


@pytest.mark.parametrize("limits", [{"max_entries": True}, {"max_entries": -1}, {"max_entries": 2.0},
                                    {"max_entries": None}, {"min_age_seconds": True}, {"min_age_seconds": "1"}])
def test_invalid_listing_limits_are_rejected_before_reading(tmp_path, limits):
    with patch.object(translation_library.os, "scandir") as scandir, pytest.raises(ValueError, match="inspeção"):
        translation_library.inspect_staging_directories(tmp_path, **limits)
    scandir.assert_not_called()


def test_missing_library_folder_is_an_empty_inspection(tmp_path):
    result = translation_library.inspect_staging_directories(tmp_path / "ausente", min_age_seconds=7200)
    assert result == translation_library.StagingInspection(0, (), 7200)


def test_inspection_cancelled_while_scanning_raises(tmp_path):
    for name in (".a.tmp-1", ".b.tmp-1"):
        (tmp_path / name).mkdir()
    checks = iter([False, True])
    with pytest.raises(translation_library.StagingInspectionCanceled):
        translation_library.inspect_staging_directories(tmp_path, min_age_seconds=0, should_cancel=lambda: next(checks))


def test_inspection_counts_old_recent_and_future_and_ignores_non_staging(tmp_path):
    now = time.time()
    plan = {".velha.tmp-1": now - 5000, ".recente.tmp-1": now - 10, ".futura.tmp-1": now + 500,
            "pacote": now - 5000}
    for name, stamp in plan.items():
        (tmp_path / name).mkdir()
        os.utime(tmp_path / name, (stamp, stamp))
    (tmp_path / ".arquivo.tmp-1").write_bytes(b"nao e pasta")
    os.utime(tmp_path / ".arquivo.tmp-1", (now - 5000, now - 5000))
    result = translation_library.inspect_staging_directories(tmp_path, now=now, min_age_seconds=3600)
    assert (result.total, result.recent_count, result.future_count) == (1, 1, 1)
    assert [entry.name for entry in result.entries] == [".velha.tmp-1"]
    assert result.entries[0].age_seconds == pytest.approx(5000, abs=1)


def _listing(*names):
    entries = tuple(translation_library.StagingEntry(name, 100000) for name in names)
    return translation_library.StagingInspection(len(entries), entries)


def test_staging_details_mark_vanished_or_replaced_folders_inaccessible(tmp_path):
    (tmp_path / ".virou-arquivo.tmp-1").write_bytes(b"x")
    (tmp_path / ".ok.tmp-1").mkdir()
    (tmp_path / ".ok.tmp-1" / "a.pgn").write_bytes(b"x")
    with patch.object(translation_library, "inspect_staging_directories",
                      return_value=_listing(".sumiu.tmp-1", ".virou-arquivo.tmp-1", ".ok.tmp-1")):
        result = translation_library.inspect_staging_details(tmp_path)
    assert result == (
        translation_library.StagingDetail(".sumiu.tmp-1", "inaccessible"),
        translation_library.StagingDetail(".virou-arquivo.tmp-1", "inaccessible"),
        translation_library.StagingDetail(".ok.tmp-1", "ok", 1, False, 0),
    )


def test_staging_details_report_a_folder_that_changed_during_counting(tmp_path):
    folder = tmp_path / ".mexida.tmp-1"
    folder.mkdir()
    (folder / "a.pgn").write_bytes(b"x")
    os.utime(folder, (1, 1))
    real = os.scandir
    def scandir_and_write(path):
        iterator = real(path)
        (folder / "novo.pgn").write_bytes(b"chegou agora")
        os.utime(folder, (2, 2))
        return iterator
    with patch.object(translation_library, "inspect_staging_directories", return_value=_listing(folder.name)), \
         patch.object(translation_library.os, "scandir", side_effect=scandir_and_write):
        result = translation_library.inspect_staging_details(tmp_path)
    assert result == (translation_library.StagingDetail(folder.name, "changed"),)


def test_staging_details_count_manifest_pgn_and_other_entries(tmp_path):
    folder = tmp_path / ".conta.tmp-1"
    folder.mkdir()
    for name in ("MANIFESTO.JSON", "a.PGN", "b.pgn", "notas.txt"):
        (folder / name).write_bytes(b"x")
    (folder / "sub.pgn").mkdir()
    with patch.object(translation_library, "inspect_staging_directories", return_value=_listing(folder.name)):
        result = translation_library.inspect_staging_details(tmp_path)
    assert result == (translation_library.StagingDetail(folder.name, "ok", 2, True, 2),)


@pytest.mark.parametrize("cancel_at", [2, 3])
def test_staging_details_cancel_between_folders_or_entries(tmp_path, cancel_at):
    (tmp_path / ".a.tmp-1").mkdir()
    (tmp_path / ".b.tmp-1").mkdir()
    (tmp_path / ".b.tmp-1" / "x.pgn").write_bytes(b"x")
    calls = []
    def cancel():
        calls.append(1)
        return len(calls) >= cancel_at
    # .a vazia: 1a chamada antes de .a, 2a antes de .b, 3a dentro de .b
    with patch.object(translation_library, "inspect_staging_directories", return_value=_listing(".a.tmp-1", ".b.tmp-1")), \
         pytest.raises(translation_library.StagingInspectionCanceled):
        translation_library.inspect_staging_details(tmp_path, should_cancel=cancel)
    assert len(calls) == cancel_at


@pytest.mark.skipif(os.name != "nt", reason="juncao e do Windows")
def test_staging_details_do_not_follow_a_junction(tmp_path):
    import _winapi
    alvo = tmp_path / "fora"
    alvo.mkdir()
    (alvo / "segredo.pgn").write_bytes(b"x")
    _winapi.CreateJunction(str(alvo), str(tmp_path / ".juncao.tmp-1"))
    with patch.object(translation_library, "inspect_staging_directories", return_value=_listing(".juncao.tmp-1")):
        result = translation_library.inspect_staging_details(tmp_path)
    assert result == (translation_library.StagingDetail(".juncao.tmp-1", "inaccessible"),)
