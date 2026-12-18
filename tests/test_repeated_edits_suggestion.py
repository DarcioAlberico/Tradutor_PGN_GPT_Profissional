from types import SimpleNamespace
from unittest.mock import Mock, patch
import pytest
from contextlib import nullcontext

from tradutor_pgn.curation_state import CandidateDeferred, CandidateIgnored
from tradutor_pgn.glossary_catalog import GlossaryConflictError, GlossaryDuplicateError
from tradutor_pgn.repeated_edits_window import RepeatedEditsWindow
from tradutor_pgn import repeated_edits_window


def window(item=None, target="pt"):
    editor = SimpleNamespace(
        current_item=lambda: item or {"old": "rook", "new": "torre"},
        snapshot=SimpleNamespace(catalog_revision=7), source_language="en", target_language=target, source_file="work.pgn",
        catalog=SimpleNamespace(add=Mock(return_value=SimpleNamespace(warning=None))),
        notify_glossary_change=Mock(), refresh=Mock(), win=object(),
    )
    editor.candidate_available = lambda candidate: RepeatedEditsWindow.candidate_available(editor, candidate)
    return editor


@pytest.fixture(autouse=True)
def isolated_decisions():
    with patch("tradutor_pgn.repeated_edits_window.decision_keys", return_value=(set(), set())), \
         patch("tradutor_pgn.repeated_edits_window.available_candidate", side_effect=lambda *_args: nullcontext()):
        yield


def test_create_suggestion_uses_pair_scope_and_does_not_apply_to_database():
    editor = window()
    with patch("tradutor_pgn.repeated_edits_window.messagebox.showinfo"):
        RepeatedEditsWindow.create_suggestion_rule(editor)
    draft, revision = editor.catalog.add.call_args.args
    assert (draft.original_text, draft.replacement_text, draft.rule_type, draft.scope) == (
        "rook", "torre", "suggestion", "en>pt")
    assert revision == 7
    editor.notify_glossary_change.assert_called_once()
    editor.refresh.assert_called_once_with(keep=("rook", "torre"))


def test_create_suggestion_refuses_an_unspecified_target():
    editor = window(target=None)
    with patch("tradutor_pgn.repeated_edits_window.messagebox.showwarning"):
        RepeatedEditsWindow.create_suggestion_rule(editor)
    editor.catalog.add.assert_not_called()


def test_concurrent_catalog_change_does_not_create_suggestion():
    editor = window()
    editor.catalog.add.side_effect = GlossaryConflictError(None, 7, 8)
    with patch("tradutor_pgn.repeated_edits_window.messagebox.showwarning"):
        RepeatedEditsWindow.create_suggestion_rule(editor)
    editor.notify_glossary_change.assert_not_called()


def test_automatic_rule_also_refuses_missing_target():
    editor = window(target=None)
    with patch("tradutor_pgn.repeated_edits_window.messagebox.showwarning"), \
         patch("tradutor_pgn.repeated_edits_window.preview_automatic_rule_impact") as preview:
        RepeatedEditsWindow.create_automatic_rule(editor)
    preview.assert_not_called()
    editor.catalog.add.assert_not_called()


def test_candidate_filter_searches_without_accents_and_shows_uncovered_rules():
    items = [
        {"old": "bispo", "new": "peão", "rule_produces": None},
        {"old": "torre", "new": "peão", "rule_produces": "peão"},
        {"old": "rei", "new": "peão", "rule_produces": "rei"},
    ]
    result = repeated_edits_window.filter_candidates(items, "PEAO", uncovered_only=True)
    assert [item["old"] for item in result] == ["bispo", "rei"]


def test_candidate_filter_applies_minimum_frequency_with_search():
    items = [{"old": "rook", "new": "torre", "count": 2},
             {"old": "rook", "new": "castelo", "count": 8},
             {"old": "bishop", "new": "bispo", "count": 12}]
    assert [i["new"] for i in repeated_edits_window.filter_candidates(items, "rook", minimum_count=5)] == ["castelo"]


def test_candidate_search_includes_displayed_rule_label():
    items = [{"old": "rook", "new": "torre", "rule_label": "automática"},
             {"old": "rook", "new": "castelo", "rule_label": "sugestão"}]
    assert [i["new"] for i in repeated_edits_window.filter_candidates(items, "rook automatica")] == ["torre"]
    assert [i["new"] for i in repeated_edits_window.filter_candidates(items, "sugestao")] == ["castelo"]


def test_candidate_search_shortcut_moves_focus_to_search():
    search = SimpleNamespace(focus_set=Mock())
    editor = SimpleNamespace(search_entry=search)
    assert RepeatedEditsWindow.focus_search(editor) == "break"
    search.focus_set.assert_called_once()


def test_candidate_page_shortcuts_respect_bounds_and_do_not_render_when_empty():
    editor = SimpleNamespace(page_index=0, page_count=3, apply_candidate_filter=Mock())
    assert RepeatedEditsWindow.page_shortcut(editor, "first") == "break"
    editor.apply_candidate_filter.assert_not_called()
    assert RepeatedEditsWindow.page_shortcut(editor, "last") == "break"
    assert editor.page_index == 2
    editor.apply_candidate_filter.assert_called_once_with(retain_selection=False)
    editor.page_count = 0
    editor.apply_candidate_filter.reset_mock()
    RepeatedEditsWindow.page_shortcut(editor, "first")
    editor.apply_candidate_filter.assert_not_called()


def test_select_candidate_shortcut_navigates_inside_and_between_pages():
    editor = SimpleNamespace(items=["a", "b"], selected=0, page_index=0, page_count=2, select=Mock())
    def change_page(delta):
        editor.page_index += delta
        editor.items = ["c"] if delta > 0 else ["a", "b"]
        editor.selected = 0
    editor.change_page = Mock(side_effect=change_page)
    assert RepeatedEditsWindow.select_candidate_shortcut(editor, -1) == "break"
    editor.select.assert_not_called()
    RepeatedEditsWindow.select_candidate_shortcut(editor, 1)
    editor.select.assert_called_once_with(1)
    editor.selected = 1
    RepeatedEditsWindow.select_candidate_shortcut(editor, 1)
    assert editor.page_index == 1
    RepeatedEditsWindow.select_candidate_shortcut(editor, -1)
    assert editor.page_index == 0
    assert editor.select.call_args.args == (1,)


def test_selected_candidate_is_scrolled_into_view():
    canvas = SimpleNamespace(bbox=lambda _: (0, 0, 200, 1000), canvasy=lambda _: 0,
                             winfo_height=lambda: 100, yview_moveto=Mock())
    button = SimpleNamespace(winfo_y=lambda: 400, winfo_height=lambda: 30)
    editor = SimpleNamespace(selected=0, buttons=[button], rows_frame=SimpleNamespace(_parent_canvas=canvas))
    RepeatedEditsWindow._reveal_selected(editor)
    canvas.yview_moveto.assert_called_once_with(0.33)


def test_ignored_candidates_are_hidden_by_default_and_can_be_shown():
    items = [{"old": "rook", "new": "torre", "rule_produces": None, "ignored": True},
             {"old": "bishop", "new": "bispo", "rule_produces": None, "ignored": False}]
    assert [item["old"] for item in repeated_edits_window.filter_candidates(items)] == ["bishop"]
    assert len(repeated_edits_window.filter_candidates(items, show_ignored=True)) == 2
    assert [item["old"] for item in repeated_edits_window.filter_candidates(items, only_ignored=True)] == ["rook"]
    assert repeated_edits_window.filter_candidates(items, "bishop", only_ignored=True) == []


def test_copy_candidate_copies_only_selected_pair():
    clipboard = SimpleNamespace(clipboard_clear=Mock(), clipboard_append=Mock())
    editor = SimpleNamespace(current_item=lambda: {"old": "rook", "new": "torre"}, win=clipboard)
    RepeatedEditsWindow.copy_candidate(editor)
    clipboard.clipboard_clear.assert_called_once()
    clipboard.clipboard_append.assert_called_once_with("rook → torre")


def test_copy_shortcut_invokes_copy_once_and_stops_event():
    editor = SimpleNamespace(copy_candidate=Mock())
    assert RepeatedEditsWindow.copy_candidate_shortcut(editor) == "break"
    editor.copy_candidate.assert_called_once()


def test_candidate_pagination_exposes_items_beyond_the_first_40():
    candidates = list(range(85))
    page, index, pages = repeated_edits_window.candidate_page(candidates, 1)
    assert page == list(range(40, 80))
    assert (index, pages) == (1, 3)
    page, index, pages = repeated_edits_window.candidate_page(candidates, 99)
    assert page == list(range(80, 85)) and (index, pages) == (2, 3)


def test_restore_all_only_targets_ignored_candidates_from_this_list():
    editor = SimpleNamespace(
        all_items=[{"old": "a", "new": "b", "ignored": True},
                   {"old": "c", "new": "d", "ignored": False}],
        source_file="work.pgn", source_language="en", target_language="pt",
        ignored_available=True, decision_revision=0, refresh=Mock(), win=object(),
        search_var=SimpleNamespace(get=lambda: ""), uncovered_var=SimpleNamespace(get=lambda: False),
        frequency_var=SimpleNamespace(get=lambda: "Todas as frequências"),
    )
    with patch("tradutor_pgn.repeated_edits_window.restore_ignored") as restore:
        RepeatedEditsWindow.restore_all_ignored(editor)
    assert len(restore.call_args.args[0]) == 1
    editor.refresh.assert_called_once()


def test_bulk_restore_respects_search_and_uncovered_filter_across_pages():
    items = [{"old": f"term{i}", "new": "novo", "ignored": True, "rule_produces": None}
             for i in range(60)]
    items += [{"old": "term-other", "new": "novo", "ignored": True, "rule_produces": "novo"},
              {"old": "not-matching", "new": "novo", "ignored": True, "rule_produces": None}]
    editor = SimpleNamespace(all_items=items, source_file="work.pgn", source_language="en", target_language="pt",
                             ignored_available=True, decision_revision=0, refresh=Mock(), win=object(),
                             search_var=SimpleNamespace(get=lambda: "term"), uncovered_var=SimpleNamespace(get=lambda: True),
                             frequency_var=SimpleNamespace(get=lambda: "Todas as frequências"))
    with patch("tradutor_pgn.repeated_edits_window.restore_ignored") as restore:
        RepeatedEditsWindow.restore_all_ignored(editor)
    assert len(restore.call_args.args[0]) == 60
    editor.refresh.assert_called_once()


def test_bulk_restore_respects_minimum_frequency():
    items = [{"old": "rook", "new": "torre", "count": 3, "ignored": True},
             {"old": "bishop", "new": "bispo", "count": 10, "ignored": True}]
    editor = SimpleNamespace(all_items=items, source_file="work.pgn", source_language="en", target_language="pt",
                             ignored_available=True, decision_revision=0, refresh=Mock(), win=object(),
                             search_var=SimpleNamespace(get=lambda: ""), uncovered_var=SimpleNamespace(get=lambda: False),
                             frequency_var=SimpleNamespace(get=lambda: "Ao menos 10 ocorrências"))
    with patch("tradutor_pgn.repeated_edits_window.restore_ignored") as restore:
        RepeatedEditsWindow.restore_all_ignored(editor)
    assert restore.call_args.args[0] == [repeated_edits_window.candidate_key("work.pgn", "en", "pt", "bishop", "bispo")]


def test_bulk_restore_respects_structured_search_and_passes_revision():
    items = [{"old": f"torre {i}", "new": "rook", "count": i, "lines": i,
              "ignored": True, "rule_produces": None} for i in range(60)]
    editor = SimpleNamespace(all_items=items, source_file="work.pgn", source_language="en", target_language="pt",
                             ignored_available=True, decision_revision=17, refresh=Mock(), win=object(),
                             search_var=SimpleNamespace(get=lambda: "antes:torre frequência:>=55"),
                             uncovered_var=SimpleNamespace(get=lambda: False),
                             frequency_var=SimpleNamespace(get=lambda: "Todas as frequências"))
    with patch("tradutor_pgn.repeated_edits_window.restore_ignored") as restore:
        RepeatedEditsWindow.restore_all_ignored(editor)
    assert len(restore.call_args.args[0]) == 5
    assert restore.call_args.kwargs == {"expected_revision": 17}


def test_an_ignored_candidate_cannot_be_created_from_a_stale_window():
    editor = window()
    editor.source_file = "work.pgn"
    key = repeated_edits_window.candidate_key("work.pgn", "en", "pt", "rook", "torre")
    with patch("tradutor_pgn.repeated_edits_window.decision_keys", return_value=({key}, set())), \
         patch("tradutor_pgn.repeated_edits_window.messagebox.showwarning"):
        RepeatedEditsWindow.create_suggestion_rule(editor)
    editor.catalog.add.assert_not_called()


def test_automatic_creation_rechecks_curadoria_after_the_preview():
    editor = window()
    editor.win = SimpleNamespace(winfo_exists=lambda: True)
    editor.app = object()
    key = repeated_edits_window.candidate_key("work.pgn", "en", "pt", "rook", "torre")
    def preview(_app, _entry, *, parent, on_decision):
        on_decision(True)
    with patch("tradutor_pgn.repeated_edits_window.decision_keys", side_effect=[(set(), set()), ({key}, set())]), \
         patch("tradutor_pgn.repeated_edits_window.preview_automatic_rule_impact", side_effect=preview), \
         patch("tradutor_pgn.repeated_edits_window.messagebox.showwarning"):
        RepeatedEditsWindow.create_automatic_rule(editor)
    editor.catalog.add.assert_not_called()


def test_suggestion_is_not_created_if_candidate_becomes_ignored_before_commit():
    editor = window()
    from tradutor_pgn.curation_state import CandidateIgnored
    with patch("tradutor_pgn.repeated_edits_window.available_candidate", side_effect=CandidateIgnored()), \
         patch("tradutor_pgn.repeated_edits_window.messagebox.showwarning"):
        RepeatedEditsWindow.create_suggestion_rule(editor)
    editor.catalog.add.assert_not_called()


def test_candidates_can_be_sorted_by_comments_or_alphabetically():
    items = [{"old": "torre", "new": "x", "count": 10, "lines": 2},
             {"old": "bispo", "new": "y", "count": 5, "lines": 4},
             {"old": "peão", "new": "z", "count": 5, "lines": 4}]
    assert [i["old"] for i in repeated_edits_window.sort_candidates(items, "Mais comentários")] == ["bispo", "peão", "torre"]
    assert [i["old"] for i in repeated_edits_window.sort_candidates(items, "Ordem alfabética")] == ["bispo", "peão", "torre"]
    assert items[0]["old"] == "torre"


def test_candidates_can_show_rare_changes_first():
    items = [{"old": "torre", "new": "x", "count": 10, "lines": 2},
             {"old": "bispo", "new": "y", "count": 5, "lines": 4},
             {"old": "peão", "new": "z", "count": 5, "lines": 3}]
    assert [i["old"] for i in repeated_edits_window.sort_candidates(items, "Menor frequência")] == ["peão", "bispo", "torre"]
    assert [i["old"] for i in repeated_edits_window.sort_candidates(items, "Menos comentários")] == ["torre", "peão", "bispo"]


def message_boxes():
    boxes = SimpleNamespace(showinfo=Mock(), showwarning=Mock(), showerror=Mock())
    return boxes, patch.multiple("tradutor_pgn.repeated_edits_window.messagebox",
                                 showinfo=boxes.showinfo, showwarning=boxes.showwarning, showerror=boxes.showerror)


def assert_only_box(boxes, name, *args, **kwargs):
    for other in ("showinfo", "showwarning", "showerror"):
        if other != name:
            getattr(boxes, other).assert_not_called()
    getattr(boxes, name).assert_called_once_with(*args, **kwargs)


@pytest.mark.parametrize(("error", "box", "title", "message", "refreshed"), [
    (CandidateIgnored(), "showwarning", "Trocas repetidas",
     "Esta troca foi ignorada. Restaure-a antes de criar uma regra.", True),
    (CandidateDeferred(), "showwarning", "Trocas repetidas",
     "Esta troca foi adiada. Retome-a antes de criar uma regra.", True),
    (GlossaryConflictError(None, 7, 8), "showwarning", "Conflito de revisão",
     "O catálogo mudou. Nenhuma sugestão foi adicionada; revise a lista atualizada.", True),
    (GlossaryDuplicateError(), "showinfo", "Trocas repetidas", "Esta sugestão já existe neste escopo.", True),
    (RuntimeError("disco cheio"), "showerror", "Trocas repetidas",
     "Não foi possível criar a sugestão:\ndisco cheio", False),
], ids=["ignored", "deferred", "conflict", "duplicate", "failure"])
def test_a_suggestion_that_cannot_be_written_says_why_and_notifies_nobody(error, box, title, message, refreshed):
    editor = window()
    editor.catalog.add.side_effect = error
    boxes, patched = message_boxes()
    with patched:
        RepeatedEditsWindow.create_suggestion_rule(editor)
    assert_only_box(boxes, box, title, message, parent=editor.win)
    editor.notify_glossary_change.assert_not_called()
    assert editor.refresh.call_args_list == ([((), {"keep": ("rook", "torre")})] if refreshed else [])


@pytest.mark.parametrize(("warning", "box", "message"), [
    (None, "showinfo", "Sugestão adicionada ao glossário; nenhuma tradução foi alterada."),
    ("Regra parecida no escopo.", "showwarning", "Regra parecida no escopo."),
])
def test_a_written_suggestion_reports_the_catalog_warning_or_the_success(warning, box, message):
    editor = window()
    editor.catalog.add.return_value = SimpleNamespace(warning=warning)
    order = Mock()
    editor.notify_glossary_change = order.notify
    editor.refresh = order.refresh
    boxes, patched = message_boxes()
    with patched:
        getattr(boxes, box).side_effect = lambda *args, **kwargs: order.box(*args, **kwargs)
        RepeatedEditsWindow.create_suggestion_rule(editor)
    assert_only_box(boxes, box, "Trocas repetidas", message, parent=editor.win)
    assert [call[0] for call in order.mock_calls] == ["notify", "refresh", "box"]


def automatic_window():
    editor = window()
    editor.win = SimpleNamespace(winfo_exists=lambda: True)
    editor.app = object()
    return editor


def run_automatic(editor, decision=True):
    boxes, patched = message_boxes()

    def preview(_app, _entry, *, parent, on_decision):
        on_decision(decision)

    with patched, patch("tradutor_pgn.repeated_edits_window.preview_automatic_rule_impact", side_effect=preview), \
         patch("tradutor_pgn.repeated_edits_window.apply_automatic_rules_to_database") as apply:
        RepeatedEditsWindow.create_automatic_rule(editor)
    return boxes, apply


@pytest.mark.parametrize(("error", "box", "title", "message", "refreshed"), [
    (CandidateIgnored(), "showwarning", "Trocas repetidas",
     "Esta troca foi ignorada. Restaure-a antes de criar uma regra.", True),
    (CandidateDeferred(), "showwarning", "Trocas repetidas",
     "Esta troca foi adiada. Retome-a antes de criar uma regra.", True),
    (GlossaryConflictError(None, 7, 8), "showwarning", "Conflito de revisão",
     "O catálogo mudou. Nada foi adicionado ou aplicado. Revise a lista recarregada.", True),
    (GlossaryDuplicateError(), "showinfo", "Trocas repetidas", "Esta regra já existe neste tipo e escopo.", True),
    (RuntimeError("disco cheio"), "showerror", "Trocas repetidas",
     "Erro ao gravar a regra no glossário:\ndisco cheio", False),
], ids=["ignored", "deferred", "conflict", "duplicate", "failure"])
def test_an_automatic_rule_that_cannot_be_written_is_not_applied(error, box, title, message, refreshed):
    editor = automatic_window()
    editor.catalog.add.side_effect = error
    boxes, apply = run_automatic(editor)
    assert_only_box(boxes, box, title, message, parent=editor.win)
    apply.assert_not_called()
    editor.notify_glossary_change.assert_not_called()
    assert editor.refresh.call_args_list == ([((), {"keep": ("rook", "torre")})] if refreshed else [])


@pytest.mark.parametrize("warning", [None, "Regra parecida no escopo."])
def test_a_written_automatic_rule_is_applied_only_to_this_work(warning):
    editor = automatic_window()
    editor.catalog.add.return_value = SimpleNamespace(warning=warning)
    boxes, apply = run_automatic(editor)
    draft, revision = editor.catalog.add.call_args.args
    assert (draft.original_text, draft.replacement_text, draft.rule_type, draft.scope, revision) == (
        "rook", "torre", "automatic", "en>pt", 7)
    editor.notify_glossary_change.assert_called_once()
    editor.refresh.assert_called_once_with(keep=("rook", "torre"))
    if warning:
        assert_only_box(boxes, "showwarning", "Trocas repetidas", warning, parent=editor.win)
    else:
        boxes.showwarning.assert_not_called()
    assert apply.call_args.args == (editor.app,)
    kwargs = dict(apply.call_args.kwargs)
    assert callable(kwargs.pop("on_finish"))
    assert kwargs == {"target_language": "pt", "parent": editor.win, "source_language": "en",
                      "source_file": "work.pgn",
                      "automatic_rules": [("rook", "torre")]}


@pytest.mark.parametrize("still_open", [True, False])
def test_declined_or_closed_automatic_preview_writes_nothing(still_open):
    editor = automatic_window()
    editor.win = SimpleNamespace(winfo_exists=lambda: still_open)
    boxes, apply = run_automatic(editor, decision=not still_open)
    editor.catalog.add.assert_not_called()
    apply.assert_not_called()
    for name in ("showinfo", "showwarning", "showerror"):
        getattr(boxes, name).assert_not_called()


class Recorder:
    """Widget falso que anota cada configure, na ordem."""

    def __init__(self, log, name):
        self.log, self.name = log, name

    def configure(self, **options):
        self.log.append((self.name, options))


def bare_window(log, **attributes):
    janela = object.__new__(RepeatedEditsWindow)
    for name in ("page_label", "btn_previous", "btn_next", "btn_restore_ignored", "btn_restore_deferred",
                 "summary_label", "example_menu", "btn_example_history", "detail_label", "btn_ignore",
                 "btn_defer", "btn_create", "btn_suggest", "hint_label", "btn_example", "btn_copy"):
        setattr(janela, name, Recorder(log, name))
    janela.example_choice = SimpleNamespace(set=lambda value: log.append(("example_choice", value)))
    values = {"search_var": "", "uncovered_var": False, "show_ignored_var": False, "show_deferred_var": False,
              "only_ignored_var": False, "only_deferred_var": False, "frequency_var": "Todas as frequências",
              "sort_var": "Frequência"}
    for name, value in values.items():
        setattr(janela, name, SimpleNamespace(get=lambda value=value: value))
    janela.source_language, janela.target_language = "en", "pt"
    janela.snapshot, janela.ignored_available = object(), True
    janela.events, janela.all_items, janela.items = [], [], []
    janela.selected, janela.page_index, janela.page_count, janela.rows_frame = None, 0, 0, object()
    for name, value in attributes.items():
        if name in values:
            value = SimpleNamespace(get=lambda value=value: value)
        setattr(janela, name, value)
    return janela


DETAIL_ITEM = {"old": "rook", "new": "torre", "count": 3, "lines": 2, "rule_label": "sem regra", "example_id": 9}


def test_detail_shows_the_pair_examples_and_enables_creation_in_order():
    log = []
    item = dict(DETAIL_ITEM, examples=({"comment_id": 4, "before": "a", "after": "b"},
                                       {"comment_id": 6, "before": "c", "after": "d"}))
    bare_window(log).show_detail(item)
    assert log == [
        ("example_menu", {"values": ["1/2 · ID 4", "2/2 · ID 6"], "state": "normal"}),
        ("example_choice", "1/2 · ID 4"),
        ("btn_example_history", {"state": "normal"}),
        ("detail_label", {"text": "Antes: 'rook'\nDepois: 'torre'\n3 ocorrência(s) no histórico em 2 comentário(s) "
                                  "distinto(s); 2 exemplo(s) disponível(is) de até 5 comentários distintos\n"
                                  "Regra no glossário: sem regra"}),
        ("btn_ignore", {"text": "Ignorar", "state": "normal"}),
        ("btn_defer", {"text": "Adiar", "state": "normal"}),
        ("btn_create", {"state": "normal"}),
        ("btn_suggest", {"state": "normal"}),
        ("hint_label", {"text": "A regra nova vale para o escopo 'en>pt'."}),
        ("btn_example", {"state": "normal"}),
        ("btn_copy", {"state": "normal"}),
    ]


@pytest.mark.parametrize(("item", "window_state", "expected"), [
    ({"ignored": True}, {}, ("disabled", "disabled", "Troca ignorada; restaure-a para criar uma regra.")),
    ({"deferred": True}, {}, ("disabled", "disabled", "Troca adiada; retome-a para criar uma regra.")),
    ({}, {"snapshot": None}, ("disabled", "disabled", "Recarregue o catálogo antes de criar uma regra.")),
    ({}, {"target_language": None}, ("disabled", "disabled", "Selecione um idioma de destino para criar regras.")),
    ({"rule_type": "automatic", "rule_produces": "torre"}, {},
     ("disabled", "normal", "Já há regra automática para esta troca.")),
    ({"rule_type": "automatic", "rule_produces": "castelo"}, {"source_language": None},
     ("normal", "normal", "A regra nova vale para o escopo 'pt'.")),
], ids=["ignored", "deferred", "no-catalog", "no-target", "already-automatic", "target-only-scope"])
def test_detail_says_why_a_rule_cannot_be_created(item, window_state, expected):
    log = []
    bare_window(log, **window_state).show_detail(dict(DETAIL_ITEM, **item))
    states = dict(log)
    assert (states["btn_create"]["state"], states["btn_suggest"]["state"], states["hint_label"]["text"]) == expected
    assert states["example_menu"] == {"values": ["1/1 · ID 9"], "state": "disabled"}
    assert states["btn_example_history"] == {"state": "disabled"}


@pytest.mark.parametrize(("item", "window_state", "ignore", "defer"), [
    ({"ignored": True}, {}, ("Restaurar", "normal"), ("Adiar", "normal")),
    ({"deferred": True}, {}, ("Ignorar", "normal"), ("Retomar", "normal")),
    ({}, {"target_language": None}, ("Ignorar", "disabled"), ("Adiar", "disabled")),
    ({}, {"ignored_available": False}, ("Ignorar", "disabled"), ("Adiar", "disabled")),
])
def test_detail_decision_buttons_follow_the_pair_and_the_curation_file(item, window_state, ignore, defer):
    log = []
    bare_window(log, **window_state).show_detail(dict(DETAIL_ITEM, **item))
    states = dict(log)
    assert (states["btn_ignore"]["text"], states["btn_ignore"]["state"]) == ignore
    assert (states["btn_defer"]["text"], states["btn_defer"]["state"]) == defer


def candidates(count, flags=None):
    return [{"old": f"t{i:02}", "new": "x", "count": 100 - i, "lines": 1, "rule_produces": None,
             "rule_label": "sem regra", "example_id": i, **(flags or {}).get(i, {})} for i in range(count)]


def run_filter(janela, log, *args, **kwargs):
    janela.select = Mock(side_effect=lambda index: log.append(("select", index)))
    janela.clear_detail = Mock(side_effect=lambda: log.append(("clear_detail",)))

    def render(frame, rows, build, empty):
        log.append(("rows", [row["old"] for row in rows], empty))
        return ["botao"] * len(rows)

    with patch("tradutor_pgn.repeated_edits_window.render_row_buttons", side_effect=render):
        janela.apply_candidate_filter(*args, **kwargs)


def test_filter_jumps_to_the_page_of_the_kept_pair_and_updates_every_control():
    log = []
    items = candidates(45, {3: {"ignored": True}, 7: {"deferred": True}})
    janela = bare_window(log, all_items=items, events=[1])
    run_filter(janela, log, ("t44", "x"))
    expected_rows = ["t42", "t43", "t44"]
    assert log == [
        ("page_label", {"text": "Página 2 de 2"}),
        ("btn_previous", {"state": "normal"}),
        ("btn_next", {"state": "disabled"}),
        ("btn_restore_ignored", {"state": "normal"}),
        ("btn_restore_deferred", {"state": "normal"}),
        ("rows", expected_rows, "Nenhuma troca corresponde aos filtros."),
        ("summary_label", {"text": "1 edição(ões) humana(s) nesta obra; 45 troca(s) repetida(s) listada(s). "
                                   "Correspondentes: 43."}),
        ("select", 2),
    ]
    assert (janela.page_index, janela.page_count, janela.selected) == (1, 2, None)
    assert [item["old"] for item in janela.items] == expected_rows


def test_filter_keeps_the_selected_pair_unless_told_otherwise():
    log = []
    items = candidates(5)
    janela = bare_window(log, all_items=items, events=[1], items=items, selected=3)
    run_filter(janela, log)
    assert log[-2:] == [
        ("summary_label", {"text": "1 edição(ões) humana(s) nesta obra; 5 troca(s) repetida(s) listada(s)."}),
        ("select", 3),
    ]
    assert log[:5] == [("page_label", {"text": "Página 1 de 1"}), ("btn_previous", {"state": "disabled"}),
                       ("btn_next", {"state": "disabled"}), ("btn_restore_ignored", {"state": "disabled"}),
                       ("btn_restore_deferred", {"state": "disabled"})]
    log.clear()
    janela.selected = 3
    run_filter(janela, log, retain_selection=False)
    assert log[-1] == ("select", 0)


@pytest.mark.parametrize("narrowing", [
    {"search_var": "t0"}, {"uncovered_var": True}, {"only_ignored_var": True}, {"only_deferred_var": True},
    {"frequency_var": "Ao menos 5 ocorrências"},
])
def test_any_narrowing_filter_adds_the_match_count(narrowing):
    log = []
    janela = bare_window(log, all_items=candidates(12), events=[1], **narrowing)
    run_filter(janela, log)
    summary = dict(entry for entry in log if len(entry) == 2)["summary_label"]["text"]
    assert summary.startswith("1 edição(ões) humana(s) nesta obra; 12 troca(s) repetida(s) listada(s). Correspondentes: ")


def test_filter_without_matches_clears_the_detail_and_keeps_restore_buttons_honest():
    log = []
    items = candidates(3, {1: {"ignored": True}})
    janela = bare_window(log, all_items=items, events=[1], search_var="nada", target_language=None, page_index=4)
    run_filter(janela, log)
    assert log == [
        ("page_label", {"text": "Página 0 de 0"}),
        ("btn_previous", {"state": "disabled"}),
        ("btn_next", {"state": "disabled"}),
        ("btn_restore_ignored", {"state": "disabled"}),
        ("btn_restore_deferred", {"state": "disabled"}),
        ("rows", [], "Nenhuma troca corresponde aos filtros."),
        ("summary_label", {"text": "1 edição(ões) humana(s) nesta obra; 3 troca(s) repetida(s) listada(s). "
                                   "Correspondentes: 0."}),
        ("clear_detail",),
    ]


@pytest.mark.parametrize(("window_state", "expected"), [
    ({}, "normal"), ({"target_language": None}, "disabled"), ({"ignored_available": False}, "disabled"),
])
def test_bulk_restore_buttons_need_a_target_and_readable_decisions(window_state, expected):
    log = []
    items = candidates(4, {1: {"ignored": True}, 2: {"deferred": True}})
    run_filter(bare_window(log, all_items=items, events=[1], **window_state), log)
    states = dict(entry for entry in log if len(entry) == 2)
    assert (states["btn_restore_ignored"], states["btn_restore_deferred"]) == ({"state": expected},) * 2
