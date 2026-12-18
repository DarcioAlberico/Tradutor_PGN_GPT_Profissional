from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from tradutor_pgn import glossary_editor
from tradutor_pgn.glossary_catalog import (
    CatalogSnapshot, GlossaryCatalog, GlossaryConflictError, GlossaryDuplicateError,
    GlossaryEntry, GlossaryEntryDraft, GlossaryEntryChanges,
)


@pytest.fixture
def catalog(tmp_path):
    catalog = GlossaryCatalog(str(tmp_path / "catalog.db"))
    catalog.initialize()
    catalog.add(GlossaryEntryDraft("rook", "torre"), catalog.list_entries().catalog_revision)
    catalog.add(GlossaryEntryDraft("bishop", "bispo"), catalog.list_entries().catalog_revision)
    return catalog


def test_bulk_updates_selected_entries_once(catalog):
    before = catalog.list_entries()
    ids = [entry.stable_id for entry in before.entries]
    result = catalog.update_many(ids, before.catalog_revision,
                                 GlossaryEntryChanges(rule_type="cleanup", scope="en>pt", priority=3))
    assert [(e.rule_type, e.scope, e.priority, e.revision) for e in result.snapshot.entries] == [
        ("cleanup", "en>pt", 3, 2), ("cleanup", "en>pt", 3, 2)]
    assert result.snapshot.catalog_revision == before.catalog_revision + 1


def test_bulk_rejects_stale_snapshot(catalog):
    before = catalog.list_entries()
    catalog.add(GlossaryEntryDraft("king", "rei"), before.catalog_revision)
    with pytest.raises(GlossaryConflictError):
        catalog.update_many([before.entries[0].stable_id], before.catalog_revision,
                            GlossaryEntryChanges(priority=2))
    assert catalog.list_entries().entries[0].priority == 0


def test_bulk_invalid_entry_rolls_back_all(catalog):
    before = catalog.list_entries()
    with pytest.raises(ValueError):
        catalog.update_many([e.stable_id for e in before.entries], before.catalog_revision,
                            GlossaryEntryChanges(scope="idioma-invalido"))
    assert catalog.list_entries() == before


def test_bulk_duplicate_rolls_back_all(catalog):
    before = catalog.list_entries()
    catalog.add(GlossaryEntryDraft("rook", "torre", scope="en>pt"), before.catalog_revision)
    before = catalog.list_entries()
    with pytest.raises(GlossaryDuplicateError):
        catalog.update_many([e.stable_id for e in before.entries[:2]], before.catalog_revision,
                            GlossaryEntryChanges(scope="en>pt"))
    assert catalog.list_entries() == before


def test_bulk_missing_id_and_empty_selection_are_rejected(catalog):
    before = catalog.list_entries()
    for ids in ([], [before.entries[0].stable_id, "missing"]):
        with pytest.raises(ValueError):
            catalog.update_many(ids, before.catalog_revision, GlossaryEntryChanges(priority=1))
        assert catalog.list_entries() == before


def test_bulk_does_not_bypass_automatic_rule_impact_review(catalog):
    before = catalog.list_entries()
    with pytest.raises(ValueError, match="automática"):
        catalog.update_many([before.entries[0].stable_id], before.catalog_revision,
                            GlossaryEntryChanges(rule_type="automatic"))
    assert catalog.list_entries() == before
    catalog.update(before.entries[0].stable_id, before.entries[0].revision,
                   GlossaryEntryChanges(rule_type="automatic"))
    before = catalog.list_entries()
    with pytest.raises(ValueError, match="automática"):
        catalog.update_many([before.entries[0].stable_id], before.catalog_revision,
                            GlossaryEntryChanges(priority=1))
    assert catalog.list_entries() == before


def test_preview_counts_only_actual_changes_and_hidden_selection(catalog):
    from tradutor_pgn.glossary_editor import summarize_bulk_change
    snapshot = catalog.list_entries()
    first, second = snapshot.entries
    summary = summarize_bulk_change(snapshot, {first.stable_id, second.stable_id},
                                    {first.stable_id}, "priority", 0)
    assert summary == {"selected": 2, "hidden": 1, "changed": 0}
    summary = summarize_bulk_change(snapshot, {first.stable_id, second.stable_id},
                                    {first.stable_id}, "priority", 3)
    assert summary == {"selected": 2, "hidden": 1, "changed": 2}


def test_bulk_delete_removes_only_selected_and_compacts_order(catalog):
    before = catalog.list_entries()
    catalog.add(GlossaryEntryDraft("king", "rei"), before.catalog_revision)
    before = catalog.list_entries()
    rook, bishop, king = before.entries
    result = catalog.delete_many([rook.stable_id, king.stable_id], before.catalog_revision)
    assert [e.stable_id for e in result.snapshot.entries] == [bishop.stable_id]
    assert result.snapshot.entries[0].position == 0
    assert result.snapshot.catalog_revision == before.catalog_revision + 1
    assert catalog.list_entries() == result.snapshot


def test_bulk_delete_rejects_stale_snapshot_and_changes_nothing(catalog):
    before = catalog.list_entries()
    catalog.add(GlossaryEntryDraft("king", "rei"), before.catalog_revision)
    current = catalog.list_entries()
    with pytest.raises(GlossaryConflictError):
        catalog.delete_many([before.entries[0].stable_id], before.catalog_revision)
    assert catalog.list_entries() == current


def test_bulk_delete_rejects_missing_repeated_or_empty_ids_atomically(catalog):
    before = catalog.list_entries()
    first = before.entries[0].stable_id
    for ids in ([], [first, first], [first, "missing"]):
        with pytest.raises(ValueError):
            catalog.delete_many(ids, before.catalog_revision)
        assert catalog.list_entries() == before


WARNING = glossary_editor.WARNING_COLOR


def bulk_editor(*, marked=("a", "b"), dirty=False, discard=True, visible=(0,), selected="a"):
    """Um editor sem janela: so o estado e os pontos que falam com o usuario e o catalogo."""
    editor = object.__new__(glossary_editor.GlossaryEditor)
    editor.state = glossary_editor.GlossaryEditorState()
    editor.state.snapshot = CatalogSnapshot((
        GlossaryEntry("a", "rook", "torre", "automatic", "pt", 0),
        GlossaryEntry("b", "bishop", "bispo", "suggestion", "pt", 2),
        GlossaryEntry("c", "king", "rei", "automatic", "pt", 0),
    ), 5)
    editor.state.marked_ids = set(marked)
    editor.state.filtered_indices = list(visible)
    editor.state.dirty = dirty
    editor.state.selected_id = selected
    editor.win = object()
    editor.messages = []
    editor.show_message = lambda text, color=glossary_editor.OK_COLOR: editor.messages.append((text, color))
    editor.confirm_discard_changes = Mock(return_value=discard)
    editor.finish_mutation = Mock()
    editor.delete_ids_after_backup = Mock(return_value="feito")
    editor.catalog = SimpleNamespace(update_many=Mock(return_value=SimpleNamespace(warning=None)))
    return editor


def run_bulk(editor, field, answer, confirm=True):
    with patch.object(glossary_editor.simpledialog, "askstring", return_value=answer) as ask, \
         patch.object(glossary_editor.messagebox, "askyesno", return_value=confirm) as yes, \
         patch.object(glossary_editor.messagebox, "showerror") as error:
        editor.bulk_change_metadata(field)
    return ask, yes, error


def test_bulk_change_asks_confirms_and_writes_only_the_marked_rules():
    editor = bulk_editor()
    ask, yes, error = run_bulk(editor, "priority", "7")
    ask.assert_called_once_with("Prioridade", "Informe a prioridade inteira:", parent=editor.win)
    yes.assert_called_once_with(
        "Confirmar alteração em lote",
        "Alterar prioridade para 7: 2 de 2 regra(s) serão alteradas; 1 estão fora do filtro. Continuar?",
        parent=editor.win)
    ids, revision, changes = editor.catalog.update_many.call_args.args
    assert (sorted(ids), revision, changes) == (["a", "b"], 5, GlossaryEntryChanges(priority=7))
    result = editor.catalog.update_many.return_value
    editor.finish_mutation.assert_called_once_with(result, "a")
    assert editor.messages == [("2 regra(s) processada(s).", glossary_editor.OK_COLOR)]
    error.assert_not_called()


@pytest.mark.parametrize(("field", "title", "prompt"), [
    ("scope", "Escopo", "Informe o escopo (ex.: en>pt; * para global):"),
    ("rule_type", "Tipo", "Informe sugestão ou limpeza:"),
])
def test_bulk_change_prompts_name_the_field(field, title, prompt):
    editor = bulk_editor()
    ask, _yes, _error = run_bulk(editor, field, None)
    ask.assert_called_once_with(title, prompt, parent=editor.win)
    editor.catalog.update_many.assert_not_called()
    assert editor.messages == []


def test_bulk_change_keeps_the_catalog_warning_as_the_only_message():
    editor = bulk_editor()
    editor.catalog.update_many.return_value = SimpleNamespace(warning="aviso do catalogo")
    run_bulk(editor, "priority", "7")
    editor.finish_mutation.assert_called_once()
    assert editor.messages == []


@pytest.mark.parametrize(("kwargs", "field", "answer", "message"), [
    ({"marked": ()}, "priority", "7", "Marque regras antes de alterar em lote."),
    ({}, "scope", "   ", "Informe um valor; use * para escopo global."),
    ({}, "priority", "sete", "Prioridade precisa ser um número inteiro."),
    ({}, "rule_type", "qualquer", None),
    ({}, "priority", "0", "Nenhuma regra precisa de alteração."),
], ids=["nothing-marked", "blank", "not-int", "invalid-type", "no-change"])
def test_bulk_change_refusals_explain_and_write_nothing(kwargs, field, answer, message):
    editor = bulk_editor(marked=("a",), **kwargs) if "marked" not in kwargs else bulk_editor(**kwargs)
    _ask, yes, _error = run_bulk(editor, field, answer)
    editor.catalog.update_many.assert_not_called()
    yes.assert_not_called()
    assert len(editor.messages) == 1 and editor.messages[0][1] == WARNING
    if message is not None:
        assert editor.messages[0][0] == message


def test_bulk_change_stops_when_the_draft_is_kept_or_the_batch_declined():
    editor = bulk_editor(dirty=True, discard=False)
    ask, _yes, _error = run_bulk(editor, "priority", "7")
    ask.assert_not_called()
    editor = bulk_editor()
    run_bulk(editor, "priority", "7", confirm=False)
    editor.catalog.update_many.assert_not_called()
    assert editor.messages == []


@pytest.mark.parametrize(("error", "title", "text"), [
    (GlossaryConflictError(None, 5, 6), "Alteração não aplicada", None),
    (GlossaryDuplicateError("duplicada"), "Alteração não aplicada", "duplicada"),
    (ValueError("invalida"), "Alteração não aplicada", "invalida"),
    (OSError("disco"), "Erro", "Não foi possível alterar o glossário:\ndisco"),
])
def test_bulk_change_reports_catalog_errors_and_keeps_the_state(error, title, text):
    editor = bulk_editor()
    editor.catalog.update_many.side_effect = error
    _ask, _yes, showerror = run_bulk(editor, "priority", "7")
    assert showerror.call_args.args[0] == title
    assert showerror.call_args.args[1] == (str(error) if text is None else text)
    editor.finish_mutation.assert_not_called()
    assert editor.messages == []


def test_bulk_delete_asks_with_hidden_and_automatic_counts_and_keeps_unmarked_selection():
    editor = bulk_editor(marked=("a", "b", "c"), selected="b", visible=(0, 7))
    assert editor.bulk_delete() == "feito"
    ids, title, question, done = editor.delete_ids_after_backup.call_args.args
    assert sorted(ids) == ["a", "b", "c"] and title == "Excluir regras marcadas"
    assert question == ("Excluir 3 regra(s) marcada(s) do glossário? 2 fora do filtro.\n\n"
                        "2 automática(s): a exclusão muda as traduções futuras.")
    assert done == "3 regra(s) excluída(s)"
    assert editor.delete_ids_after_backup.call_args.kwargs == {"keep_id": None}
    editor = bulk_editor(marked=("b",), selected="a")
    editor.bulk_delete()
    _ids, _title, question, _done = editor.delete_ids_after_backup.call_args.args
    assert question == "Excluir 1 regra(s) marcada(s) do glossário? 1 fora do filtro."
    assert editor.delete_ids_after_backup.call_args.kwargs == {"keep_id": "a"}


def test_bulk_delete_of_vanished_rules_still_lets_the_catalog_refuse_them():
    editor = bulk_editor(marked=("sumiu",))
    editor.bulk_delete()
    ids, _title, question, done = editor.delete_ids_after_backup.call_args.args
    assert ids == ("sumiu",)
    assert question == "Excluir 0 regra(s) marcada(s) do glossário? 0 fora do filtro."
    assert done == "0 regra(s) excluída(s)"


def test_bulk_delete_needs_marks_and_respects_the_open_draft():
    editor = bulk_editor(marked=())
    assert editor.bulk_delete() is None
    assert editor.messages == [("Marque regras antes de excluir em lote.", WARNING)]
    editor = bulk_editor(dirty=True, discard=False)
    assert editor.bulk_delete() is None
    editor.delete_ids_after_backup.assert_not_called()
