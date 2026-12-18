from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from tradutor_pgn import glossary_editor
from tradutor_pgn.glossary_catalog import CatalogSnapshot, GlossaryConflictError, GlossaryEntry
from tradutor_pgn.glossary_editor import GlossaryEditor
from tradutor_pgn.glossary_engine import SimulationItem, format_simulation_summary, simulate_rule_change


def test_impact_counts_language_pairs_independently():
    items = [SimulationItem('rook', 'en', 'pt'), SimulationItem('rook', 'fr', 'pt'),
             SimulationItem('knight', 'en', 'pt'), SimulationItem('rook', None, 'pt')]
    result = simulate_rule_change(items, [], [('rook', 'torre', 'automatic', 0, 'en>pt')])
    assert [(item.source_language, item.target_language, item.scanned, item.changed)
            for item in result.pairs] == [('en', 'pt', 2, 1), ('fr', 'pt', 1, 0), (None, 'pt', 1, 0)]


def test_summary_reports_percentage_without_rounding_incomplete_to_100():
    result = simulate_rule_change([SimulationItem('rook', 'en', 'pt')] * 999 +
                                  [SimulationItem('knight', 'en', 'pt')], [],
                                  [('rook', 'torre', 'automatic', 0, 'en>pt')], max_examples=0)
    summary = format_simulation_summary(result)
    assert '99%' in summary and '100%' not in summary


def test_summary_distinguishes_empty_input_from_no_changes():
    assert 'Nenhuma' in format_simulation_summary(simulate_rule_change([], [], []))
    summary = format_simulation_summary(simulate_rule_change([SimulationItem('rook', 'en', 'pt')], [], []))
    assert '0 de 1' in summary


def test_summary_reports_how_many_examples_are_not_shown():
    result = simulate_rule_change([SimulationItem('rook', 'en', 'pt')] * 3, [],
                                  [('rook', 'torre', 'automatic', 0, 'pt')], max_examples=1)
    assert '2' in format_simulation_summary(result) and len(result.examples) == 1


def test_nonautomatic_draft_is_explained_in_comparison_dialog():
    editor = SimpleNamespace(
        current_pair=lambda: ('rook', 'torre'), current_rule_type=lambda: 'suggestion',
        current_priority=lambda: 0, current_scope=lambda: 'pt', preview_languages=lambda: ('en', 'pt'),
        test_text_var=SimpleNamespace(get=lambda: 'rook'),
        state=SimpleNamespace(entries=[], selected_index=None), win=object(),
    )
    def run(_parent, _title, work, on_success=None, **kwargs):
        on_success(work(SimpleNamespace(cancelado=lambda: False)))
    with patch('tradutor_pgn.glossary_editor.run_with_progress', side_effect=run), \
         patch('tradutor_pgn.glossary_editor.messagebox.showinfo') as dialog:
        GlossaryEditor.compare_draft_preview(editor)
    assert 'não é automática' in dialog.call_args.args[1]


def test_changing_automatic_to_suggestion_still_shows_removal_impact():
    before = [('rook', 'torre', 'automatic', 0, 'en>pt')]
    after = [('rook', 'torre', 'suggestion', 0, 'en>pt')]
    result = simulate_rule_change([SimulationItem('rook', 'en', 'pt')], before, after)
    assert result.changed == 1
    assert (result.examples[0].before, result.examples[0].after) == ('torre', 'rook')


def test_summary_limits_pair_rows_and_reports_omitted_pairs():
    items = [SimulationItem('rook', f'lang{i}', 'pt') for i in range(12)]
    summary = format_simulation_summary(simulate_rule_change(items, [], []))
    assert 'Mais 2 par(es)' in summary
    assert 'lang10' not in summary


# Os metodos abaixo falam com o usuario e com o catalogo. Um editor sem janela
# (`object.__new__`) com widgets que anotam cada chamada mostra o que o usuario
# veria, na ordem, sem abrir Tk.

OK = glossary_editor.OK_COLOR
WARNING = glossary_editor.WARNING_COLOR

ENTRIES = (
    GlossaryEntry("a", "rook", "torre", "automatic", "pt", 0, 0, 3),
    GlossaryEntry("b", "rook", "castelo", "suggestion", "pt", 0, 1, 1),
    GlossaryEntry("c", "rook", "roque", "cleanup", "pt", 0, 2, 2),
    GlossaryEntry("d", "king", "rei", "automatic", "pt", 0, 3, 1),
)


class Widget:
    def __init__(self, log, name):
        self.log, self.name = log, name

    def __getattr__(self, method):
        if method.startswith("__"):
            raise AttributeError(method)
        return lambda *args, **kwargs: self.log.append((self.name, method, args, kwargs))


def bare_editor(log, *, selected="a", revision=5, dirty=False, discard=True):
    editor = object.__new__(GlossaryEditor)
    editor.state = glossary_editor.GlossaryEditorState()
    editor.state.snapshot = CatalogSnapshot(ENTRIES, revision)
    editor.state.entries = [(e.original_text, e.replacement_text, e.rule_type, e.priority, e.scope) for e in ENTRIES]
    editor.state.selected_id = selected
    editor.state.selected_revision = next((e.revision for e in ENTRIES if e.stable_id == selected), None)
    editor.state.dirty = dirty
    editor.form_baseline = {"stable_id": selected, "revision": editor.state.selected_revision}
    editor.win = SimpleNamespace(winfo_exists=lambda: True)
    editor.show_message = lambda text, color=OK: log.append(("message", text, color))
    editor.confirm_discard_changes = Mock(side_effect=lambda: log.append(("discard?",)) or discard)
    for name in ("finish_mutation", "report_revision_conflict", "select_entry", "clear_form",
                 "update_app_glossary", "set_dirty", "reload_all"):
        setattr(editor, name, Mock(side_effect=lambda *args, name=name, **kwargs: log.append((name, *args))))
    return editor


def conflict_widgets(editor, log):
    labels = ("Excluir", "Salvar", "Salvar como nova", "Deduplicar", "Importar CSV", "Restaurar backup", "Backup")
    editor.buttons = {label: Widget(log, label) for label in labels}
    for name in ("btn_promote_conflict", "btn_keep_conflict", "conflict_label", "conflict_bar"):
        setattr(editor, name, Widget(log, name))


def states(log):
    return {name: kwargs["state"] for name, method, _args, kwargs in
            (entry for entry in log if len(entry) == 4) if method == "configure" and "state" in kwargs}


def test_conflict_bar_names_the_winner_and_enables_the_record_actions_in_order():
    log = []
    editor = bare_editor(log)
    editor.state.conflicts = {0: "grupo"}
    conflict_widgets(editor, log)
    with patch("tradutor_pgn.glossary_editor.describe_glossary_conflict", return_value="A #1 vence") as describe:
        editor.refresh_conflict()
    describe.assert_called_once_with(editor.state.entries, 0, editor.state.conflicts)
    normal = {"state": "normal"}
    assert log == [
        ("Excluir", "configure", (), normal), ("Salvar", "configure", (), normal),
        ("Salvar como nova", "configure", (), normal), ("Deduplicar", "configure", (), normal),
        ("Importar CSV", "configure", (), normal), ("Restaurar backup", "configure", (), normal),
        ("Backup", "configure", (), normal),
        ("btn_promote_conflict", "configure", (), normal), ("btn_keep_conflict", "configure", (), normal),
        ("conflict_label", "configure", (), {"text": "A #1 vence"}), ("conflict_bar", "grid", (), {}),
    ]


@pytest.mark.parametrize(("selected", "baseline_revision", "revision", "expected"), [
    (None, None, 5, {"Excluir": "disabled", "Salvar": "normal", "Backup": "normal", "btn_keep_conflict": "disabled"}),
    (None, None, 0, {"Excluir": "disabled", "Salvar": "disabled", "Backup": "disabled",
                     "btn_keep_conflict": "disabled"}),
    ("a", 2, 5, {"Excluir": "disabled", "Salvar": "disabled", "Backup": "normal", "btn_keep_conflict": "disabled"}),
], ids=["new-draft", "empty-catalog", "stale-form"])
def test_conflict_bar_disables_what_an_incomplete_selection_cannot_do(selected, baseline_revision, revision, expected):
    log = []
    editor = bare_editor(log, selected=selected, revision=revision)
    if baseline_revision is not None:
        editor.form_baseline["revision"] = baseline_revision
    editor.state.conflicts = {}
    conflict_widgets(editor, log)
    with patch("tradutor_pgn.glossary_editor.describe_glossary_conflict", return_value="") as describe:
        editor.refresh_conflict()
    assert {name: states(log)[name] for name in expected} == expected
    assert states(log)["btn_promote_conflict"] == expected["btn_keep_conflict"]
    assert log[-2:] == [("conflict_label", "configure", (), {"text": ""}), ("conflict_bar", "grid_remove", (), {})]
    assert describe.call_count == (1 if selected else 0)


def test_conflict_bar_ignores_a_selection_outside_the_loaded_rows():
    log = []
    editor = bare_editor(log, selected="d")
    editor.state.entries = editor.state.entries[:2]
    conflict_widgets(editor, log)
    with patch("tradutor_pgn.glossary_editor.describe_glossary_conflict", return_value="nao") as describe:
        editor.refresh_conflict()
    describe.assert_not_called()
    assert log[-1] == ("conflict_bar", "grid_remove", (), {})


def test_keep_this_rule_backs_up_and_removes_only_the_competitors():
    log = []
    editor = bare_editor(log, selected="b")
    editor.state.conflicts = {1: {"group": [0, 1, 2], "pattern": "rook"}}
    editor.delete_ids_after_backup = Mock(return_value="ok")
    assert editor.keep_this_rule() == "ok"
    editor.delete_ids_after_backup.assert_called_once_with(
        ["a", "c"], "Manter esta regra",
        "Manter a regra #2 para 'rook' e remover 2 regra(s) que disputam o mesmo texto?\n\n"
        "#1  Automática  ->  torre\n#3  Limpeza  ->  roque",
        "2 regra(s) em conflito removida(s)", keep_id="b")


@pytest.mark.parametrize(("selected", "conflicts", "dirty", "expected"), [
    (None, {}, False, [("message", "Selecione uma regra em conflito", WARNING)]),
    ("d", {1: {"group": [0, 1], "pattern": "rook"}}, False, [("message", "Selecione uma regra em conflito", WARNING)]),
    ("b", {1: {"group": [0, 1], "pattern": "rook"}}, True, [("discard?",)]),
    ("b", {1: {"group": [1], "pattern": "rook"}}, False,
     [("message", "A regra que vence é mais curta e vale para outros textos; use Priorizar esta", WARNING)]),
], ids=["no-selection", "not-in-conflict", "draft-kept", "loses-to-shorter-rule"])
def test_keep_this_rule_refusals_delete_nothing(selected, conflicts, dirty, expected):
    log = []
    editor = bare_editor(log, selected=selected, dirty=dirty, discard=False)
    editor.state.conflicts = conflicts
    editor.delete_ids_after_backup = Mock()
    assert editor.keep_this_rule() is None
    editor.delete_ids_after_backup.assert_not_called()
    assert log == expected


def preview_editor(log, sample):
    editor = bare_editor(log)
    editor.preview_text = Widget(log, "preview")
    editor.preview_status_label = Widget(log, "status")
    editor.test_text_var = SimpleNamespace(get=lambda: sample)
    return editor


@pytest.mark.parametrize(("mode", "colors"), [("Light", ("#bbf7d0", "#111827")), ("Dark", ("#14532d", "#ffffff"))])
def test_preview_highlights_what_the_glossary_changed(mode, colors):
    log = []
    with patch("tradutor_pgn.glossary_editor.ctk.get_appearance_mode", return_value=mode):
        preview_editor(log, "the rook moves").set_preview_text("the torre moves")
    background, foreground = colors
    assert log[:3] == [("preview", "configure", (), {"state": "normal"}), ("preview", "delete", ("1.0", "end"), {}),
                       ("preview", "insert", ("1.0", "the torre moves"), {})]
    assert log[3] == ("preview", "tag_config", ("preview_change",), {"background": background, "foreground": foreground})
    added = [entry[2] for entry in log if entry[1] == "tag_add"]
    assert added and all(tag == "preview_change" for tag, _start, _end in added)
    assert added[0][1:] == ("1.0+4c", "1.0+9c")
    assert log[-2:] == [("preview", "configure", (), {"state": "disabled"}),
                        ("status", "configure", (), {"text": "Texto alterado"})]


@pytest.mark.parametrize(("sample", "value", "status", "text"), [
    ("rook", "rook", None, "Sem alteração"),
    ("rook" * 501, "torre", None, "Texto alterado"),
    ("rook \U0001F600", "torre \U0001F600", None, "Texto alterado"),
    ("rook", "rook", "Mensagem do motor", "Mensagem do motor"),
], ids=["unchanged", "too-long", "astral", "explicit-status"])
def test_preview_without_highlight_still_reports_the_status(sample, value, status, text):
    log = []
    preview_editor(log, sample).set_preview_text(value, status)
    assert [entry[1] for entry in log] == ["configure", "delete", "insert", "configure", "configure"]
    assert log[-1] == ("status", "configure", (), {"text": text})


def delete_editor(log, **kwargs):
    editor = bare_editor(log, **kwargs)
    editor.require_selected_record = Mock(return_value=("b", 1))
    editor.catalog = SimpleNamespace(delete=Mock(return_value=SimpleNamespace(warning=None)))
    return editor


@pytest.mark.parametrize(("after", "expected"), [([0, 1, 2], ("select_entry", 1)), ([0, 2, 3], ("select_entry", 2)),
                                                 ([0], ("select_entry", 0)),
                                                 ([], ("clear_form",))])
def test_delete_current_selects_the_next_row_shown(after, expected):
    log = []
    editor = delete_editor(log, selected="b")
    editor.finish_mutation.side_effect = lambda result: (log.append(("finish_mutation", result)),
                                                         setattr(editor.state, "filtered_indices", after))
    with patch.object(glossary_editor.messagebox, "askyesno", return_value=True) as ask:
        editor.delete_current()
    ask.assert_called_once_with("Excluir entrada", "Excluir a entrada selecionada do glossário?", parent=editor.win)
    editor.catalog.delete.assert_called_once_with("b", 1)
    assert log == [("message", "Entrada excluída", OK), ("finish_mutation", editor.catalog.delete.return_value),
                   expected]


def test_delete_current_refusals_and_failures_change_nothing():
    log = []
    editor = delete_editor(log, selected=None)
    editor.delete_current()
    assert log == [("message", "Selecione uma entrada", WARNING)]
    editor.require_selected_record.assert_not_called()

    log.clear()
    editor = delete_editor(log)
    editor.require_selected_record.return_value = None
    with patch.object(glossary_editor.messagebox, "askyesno") as ask:
        editor.delete_current()
    ask.assert_not_called()

    editor = delete_editor(log)
    with patch.object(glossary_editor.messagebox, "askyesno", return_value=False):
        editor.delete_current()
    editor.catalog.delete.assert_not_called()

    conflict = GlossaryConflictError("b", 1, 2)
    editor = delete_editor(log)
    editor.catalog.delete.side_effect = conflict
    with patch.object(glossary_editor.messagebox, "askyesno", return_value=True):
        editor.delete_current()
    editor.report_revision_conflict.assert_called_once_with(conflict)
    editor.finish_mutation.assert_not_called()

    editor = delete_editor(log)
    editor.catalog.delete.side_effect = OSError("disco")
    with patch.object(glossary_editor.messagebox, "askyesno", return_value=True), \
         patch.object(glossary_editor.messagebox, "showerror") as error:
        editor.delete_current()
    error.assert_called_once_with("Erro", "Erro ao excluir entrada:\ndisco", parent=editor.win)
    editor.finish_mutation.assert_not_called()


def import_editor(log, tmp_path, *, mirror=False, dirty=False, discard=True):
    editor = bare_editor(log, dirty=dirty, discard=discard)
    path = tmp_path / "glossario.txt"
    path.write_text("rook=torre\n", encoding="utf-8")
    draft = ["rook", "torre"]
    editor.current_pair = lambda: tuple(draft)
    editor.current_rule_type = lambda: "automatic"
    editor.current_priority = lambda: 0
    editor.current_scope = lambda: "pt"
    editor.import_preview_window = None
    result = SimpleNamespace(warning=None, inserted_count=2, snapshot=SimpleNamespace(catalog_revision=9))
    editor.catalog = SimpleNamespace(
        mirror_path=str(path) if mirror else None,
        preview_import=Mock(return_value=SimpleNamespace(catalog_revision=3)),
        import_entries=Mock(side_effect=lambda *args: log.append(("import", *args)) or result),
        accept_external_mirror=Mock(return_value=SimpleNamespace(warning=None, backup_path="copia.txt")),
    )
    return editor, path, draft, result


def open_import(editor, path):
    dialogs = []
    with patch("tradutor_pgn.glossary_editor.read_glossary_import", return_value=["linha"]), \
         patch("tradutor_pgn.glossary_editor.ImportPreviewDialog",
               side_effect=lambda *args, **kwargs: dialogs.append((args, kwargs)) or "dialogo"):
        editor.preview_import_file(str(path))
    (_win, _preview, confirmed, _closed), kwargs = dialogs[0]
    return confirmed, kwargs


def confirm_import(log, confirmed, *, answer=True):
    with patch("tradutor_pgn.glossary_editor.create_glossary_backup", side_effect=lambda: log.append(("backup",))), \
         patch("tradutor_pgn.glossary_editor.uuid.uuid4", return_value="op-1"), \
         patch.object(glossary_editor.messagebox, "askyesno", return_value=answer) as ask, \
         patch.object(glossary_editor.messagebox, "showerror") as error, \
         patch.object(glossary_editor.messagebox, "showwarning") as warning:
        confirmed()
    return ask, error, warning


@pytest.mark.parametrize(("warning", "message"), [(None, ("message", "Importadas 2 entrada(s) nova(s).", OK)),
                                                  ("aviso", ("message", "aviso", WARNING))])
def test_import_appends_after_a_backup_and_reports_it(tmp_path, warning, message):
    log = []
    editor, path, _draft, result = import_editor(log, tmp_path)
    result.warning = warning
    confirmed, kwargs = open_import(editor, path)
    assert kwargs == {"allow_empty": False}
    ask, _error, _warning = confirm_import(log, confirmed)
    ask.assert_not_called()
    assert log == [("backup",), ("import", ["linha"], "append", 3), ("finish_mutation", result), message]
    assert editor.last_import_result == (result, "op-1")


def test_import_asks_about_the_draft_only_when_it_changed_since_the_preview(tmp_path):
    log = []
    editor, path, draft, _result = import_editor(log, tmp_path, dirty=True, discard=False)
    confirmed, _kwargs = open_import(editor, path)
    confirm_import(log, confirmed)
    assert ("discard?",) not in log and ("backup",) in log
    log.clear()
    editor, path, draft, _result = import_editor(log, tmp_path, dirty=True, discard=False)
    confirmed, _kwargs = open_import(editor, path)
    draft[1] = "castelo"
    confirm_import(log, confirmed)
    assert log == [("discard?",)]


def test_import_failures_are_reported_without_touching_the_editor(tmp_path):
    log = []
    editor, path, _draft, _result = import_editor(log, tmp_path)
    conflict = GlossaryConflictError(None, 3, 4)
    editor.catalog.import_entries.side_effect = conflict
    confirmed, _kwargs = open_import(editor, path)
    confirm_import(log, confirmed)
    editor.report_revision_conflict.assert_called_once_with(conflict)
    editor.finish_mutation.assert_not_called()
    editor.catalog.import_entries.side_effect = OSError("disco")
    _ask, error, _warning = confirm_import(log, confirmed)
    error.assert_called_once_with("Erro", "Erro ao importar glossário:\ndisco", parent=editor.win)
    editor.finish_mutation.assert_not_called()
    assert not hasattr(editor, "last_import_result")


@pytest.mark.parametrize(("resolution", "error", "expected"), [
    (SimpleNamespace(warning=None, backup_path="copia.txt"), None,
     ("message", "Arquivo sincronizado; cópia: copia.txt", OK)),
    (SimpleNamespace(warning="espelho com aviso", backup_path="copia.txt"), None,
     ("message", "espelho com aviso", WARNING)),
    (None, ValueError("espelho mudou"), None),
], ids=["synced", "synced-with-warning", "refused"])
def test_import_of_the_reviewed_mirror_offers_to_sync_it(tmp_path, resolution, error, expected):
    log = []
    editor, path, _draft, result = import_editor(log, tmp_path, mirror=True)
    editor.catalog.accept_external_mirror.return_value = resolution
    editor.catalog.accept_external_mirror.side_effect = error
    confirmed, kwargs = open_import(editor, path)
    assert kwargs == {"allow_empty": True}
    ask, _error, warning = confirm_import(log, confirmed)
    assert ask.call_args.args[0] == "Concluir revisão do glossário"
    mirror_hash, revision = editor.catalog.accept_external_mirror.call_args.args
    assert len(mirror_hash) == 64 and revision == 9
    assert log[:3] == [("backup",), ("import", ["linha"], "append", 3), ("finish_mutation", result)]
    if expected is None:
        warning.assert_called_once_with("Revisão do glossário", "espelho mudou", parent=editor.win)
        assert len(log) == 3
    else:
        assert log[3:] == [expected]


def test_import_of_the_mirror_without_sync_reports_the_import(tmp_path):
    log = []
    editor, path, _draft, _result = import_editor(log, tmp_path, mirror=True)
    confirmed, _kwargs = open_import(editor, path)
    confirm_import(log, confirmed, answer=False)
    editor.catalog.accept_external_mirror.assert_not_called()
    assert log[-1] == ("message", "Importadas 2 entrada(s) nova(s).", OK)


class OtherEditor:
    def __init__(self, log, name, key, *, exists=True, previews=False):
        self.catalog = SimpleNamespace(_access_key=key)
        self.win = SimpleNamespace(winfo_exists=lambda: exists)
        self.import_preview_window = Widget(log, f"{name}.import") if previews else None
        self.restore_preview_window = Widget(log, f"{name}.restore") if previews else None
        self.set_dirty = lambda value: log.append((f"{name}.set_dirty", value))
        self.reload_all = lambda: log.append((f"{name}.reload_all",))


def restore_editor(log, *, dirty=False, discard=True, exists=True):
    editor = bare_editor(log, dirty=dirty, discard=discard)
    editor.win = SimpleNamespace(winfo_exists=lambda: exists)
    editor.catalog = SimpleNamespace(_access_key="k", restore=Mock(
        side_effect=lambda *args, **kwargs: log.append(("restore", args, kwargs)) or SimpleNamespace(warning=None)))
    editor._instances = [OtherEditor(log, "outra", "k", previews=True), OtherEditor(log, "alheia", "x"),
                         OtherEditor(log, "fechada", "k", exists=False)]
    return editor


def run_restore(log, editor, *, answer=True):
    preview = SimpleNamespace(backup_fingerprint="fp")
    with patch("tradutor_pgn.glossary_editor.create_glossary_backup",
               side_effect=lambda **kwargs: log.append(("backup", kwargs))), \
         patch.object(glossary_editor.messagebox, "askyesno", return_value=answer) as ask, \
         patch.object(glossary_editor.messagebox, "showerror") as error:
        editor._confirm_restore("copia.db", 5, preview)
    return ask, error


def test_restore_replaces_the_catalog_and_reloads_every_window_of_it():
    log = []
    editor = restore_editor(log)
    ask, _error = run_restore(log, editor)
    ask.assert_called_once_with(
        "Restaurar catálogo",
        "Substituir integralmente as 4 entradas pelo backup SQLite V2?\n"
        "Será criado um backup de segurança. Todas as janelas do glossário serão recarregadas; "
        "rascunhos abertos serão descartados.", parent=editor.win)
    assert log == [
        ("backup", {"protect": ("copia.db",), "prune": False}),
        ("restore", ("copia.db", 5), {"expected_backup_fingerprint": "fp"}),
        ("outra.import", "close", (), {}), ("outra.restore", "close", (), {}),
        ("outra.set_dirty", False), ("outra.reload_all",),
        ("update_app_glossary",),
        ("message", "Catálogo restaurado; janelas recarregadas.", OK),
    ]


def test_restore_warning_replaces_the_success_message():
    log = []
    editor = restore_editor(log)
    editor.catalog.restore.side_effect = lambda *args, **kwargs: SimpleNamespace(warning="restaurado com aviso")
    run_restore(log, editor)
    assert log[-1] == ("message", "restaurado com aviso", WARNING)


def test_restore_stops_before_any_backup_when_not_confirmed():
    for kwargs, answer, expected in (({"exists": False}, True, []), ({"dirty": True, "discard": False}, True,
                                                                     [("discard?",)]), ({}, False, [])):
        log = []
        editor = restore_editor(log, **kwargs)
        run_restore(log, editor, answer=answer)
        assert log == expected
        editor.catalog.restore.assert_not_called()


def test_restore_failures_are_reported_and_reload_nothing():
    log = []
    editor = restore_editor(log)
    conflict = GlossaryConflictError(None, 5, 6)
    editor.catalog.restore.side_effect = conflict
    run_restore(log, editor)
    editor.report_revision_conflict.assert_called_once_with(conflict)
    assert [entry[0] for entry in log] == ["backup", "report_revision_conflict"]
    log.clear()
    editor.catalog.restore.side_effect = OSError("disco")
    _ask, error = run_restore(log, editor)
    error.assert_called_once_with("Erro", "Erro ao restaurar catálogo:\ndisco", parent=editor.win)
    assert [entry[0] for entry in log] == ["backup"]
