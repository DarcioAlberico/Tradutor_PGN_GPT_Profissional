from types import SimpleNamespace

from tradutor_pgn import command_palette


def test_review_palette_can_toggle_suggestion_panel():
    calls = []
    editor = SimpleNamespace(current={"id": None}, toggle_suggestions=lambda: calls.append(True))
    assert command_palette.run_review_command(editor, "toggle_suggestions") is None
    assert calls == [True]


def test_bookmark_actions_are_available_through_palette():
    calls = []
    editor = SimpleNamespace(current={"id": 42},
                             save_review_bookmark=lambda: calls.append("save"),
                             restore_review_bookmark=lambda: calls.append("restore"),
                             clear_review_bookmark=lambda: calls.append("clear"))
    for command in ("bookmark_save", "bookmark_restore", "bookmark_clear"):
        assert command_palette.run_review_command(editor, command) is None
    assert calls == ["save", "restore", "clear"]
    editor.current["id"] = None
    assert command_palette.run_review_command(editor, "bookmark_save")


def test_extra_review_commands_dispatch_and_recheck_conditions():
    calls = []
    actions = {
        "previous": "previous_shortcut", "next": "next_shortcut",
        "back": "go_back_shortcut", "verify_next": "mark_and_next_shortcut",
        "board": "show_board_description", "occurrences": "open_occurrences_window",
        "repeated": "open_repeated_edits_window",
    }
    editor = SimpleNamespace(
        current={"id": 42}, state=SimpleNamespace(history_stack=[1]),
        board_fen="position", origin_occurrences=2, selected_source_file=lambda: "book.pgn",
        **{name: (lambda name=name: calls.append(name)) for name in actions.values()},
    )
    for command_id, name in actions.items():
        assert command_palette.run_review_command(editor, command_id) is None
        assert calls[-1] == name
    editor.current["id"] = None
    editor.state.history_stack.clear()
    editor.board_fen = None
    editor.origin_occurrences = 0
    editor.selected_source_file = lambda: None
    for command_id in actions:
        assert command_palette.run_review_command(editor, command_id)
    assert len(calls) == 7


def test_review_commands_can_be_found_by_label_and_shortcut():
    commands = command_palette.review_commands()
    assert {item.id for item in commands} >= {
        "search_list", "search_text", "save", "verify", "history", "qa", "shortcuts",
        "previous", "next", "back", "verify_next", "board", "occurrences", "repeated",
    }
    assert [item.id for item in command_palette.filter_commands(commands, "ctrl+f")] == ["search_text"]
    assert [item.id for item in command_palette.filter_commands(commands, "proximo aviso")] == ["qa"]


def test_review_commands_use_existing_editor_methods():
    called = []
    names = ("focus_search", "focus_editor_find", "save_shortcut", "verify_shortcut",
             "open_history_window", "next_quality_warning_shortcut", "open_shortcuts_window",
             "previous_shortcut", "next_shortcut", "go_back_shortcut", "mark_and_next_shortcut",
             "show_board_description", "open_occurrences_window", "open_repeated_edits_window")
    editor = SimpleNamespace(current={"id": 1}, state=SimpleNamespace(history_stack=[1]),
                             board_fen="position", origin_occurrences=2,
                             selected_source_file=lambda: "book.pgn", **{
        name: (lambda name=name: called.append(name)) for name in names
    })
    for command in command_palette.review_commands(editor):
        if command.action not in names:
            continue
        assert command_palette.run_review_command(editor, command.id) is None
    assert called == list(names)


def test_review_actions_requiring_a_row_recheck_it_before_running():
    called = []
    editor = SimpleNamespace(current={"id": None}, save_shortcut=lambda: called.append("save"))
    assert command_palette.run_review_command(editor, "save")
    assert called == []
    editor.current["id"] = 1
    assert command_palette.run_review_command(editor, "save") is None
    assert called == ["save"]


def test_additional_review_actions_are_available_and_guard_rows():
    actions = {"pending": "mark_pending", "copy_original": "copy_original_to_translation",
               "restore": "restore_saved_translation", "select_row": "toggle_current_row_selection",
               "clear_search": "clear_search", "glossary": "open_integrated_glossary_editor",
               "qa_export": "export_quality_report"}
    calls = []
    editor = SimpleNamespace(current={"id": 3}, **{
        name: (lambda name=name: calls.append(name)) for name in actions.values()
    })
    for command_id in actions:
        assert command_palette.run_review_command(editor, command_id) is None
    assert calls == list(actions.values())
    editor.current["id"] = None
    for command_id in ("pending", "copy_original", "restore", "select_row"):
        assert command_palette.run_review_command(editor, command_id)
    assert len(calls) == 7


def test_review_palette_batch_and_suggestion_commands_recheck_state():
    calls = []
    actions = {
        "select_page": "select_page_rows", "select_filtered": "select_all_filtered_rows",
        "clear_selection": "clear_row_selection", "verify_selection": "verify_selected_rows",
        "export_selection": "export_selected_rows", "apply_suggestion": "apply_one",
        "preview_suggestions": "apply_all",
    }
    state = SimpleNamespace(rows=[(1,)], selected_ids={1}, selected_suggestion=0)
    editor = SimpleNamespace(current={"id": 1}, state=state, current_suggestions=[("rook", "torre")],
                             **{name: (lambda name=name: calls.append(name)) for name in actions.values()})
    for key in actions:
        assert command_palette.run_review_command(editor, key) is None
    assert calls == list(actions.values())
    state.selected_ids.clear()
    state.rows = []
    state.selected_suggestion = None
    editor.current_suggestions = []
    for key in actions:
        assert command_palette.run_review_command(editor, key)
    assert calls == list(actions.values())


def test_review_palette_rejects_stale_suggestion_index():
    calls = []
    editor = SimpleNamespace(current={"id": 1},
                             state=SimpleNamespace(rows=[(1,)], selected_ids=set(), selected_suggestion=3),
                             current_suggestions=[("a", "b")], apply_one=lambda: calls.append(True))
    assert "sugestão" in command_palette.run_review_command(editor, "apply_suggestion").lower()
    assert calls == []


def test_review_palette_dispatches_status_note_and_find_commands():
    calls = []
    editor = SimpleNamespace(
        current={"id": 12},
        set_review_status=lambda status: calls.append(("status", status)),
        set_review_status_and_next=lambda status: calls.append(("advance", status)),
        save_note_shortcut=lambda: calls.append(("note",)),
        find_next_in_translation=lambda: calls.append(("find",)),
    )
    commands = ("review_reject", "review_doubt", "review_clear_status", "review_reject_next",
                "review_doubt_next", "review_save_note", "review_find_next")
    for command in commands:
        assert command_palette.run_review_command(editor, command) is None
    assert calls == [("status", "rejected"), ("status", "doubt"), ("status", ""),
                     ("advance", "rejected"), ("advance", "doubt"), ("note",), ("find",)]
    editor.current["id"] = None
    for command in commands:
        assert "tradução" in command_palette.run_review_command(editor, command).lower()
    assert len(calls) == 7
