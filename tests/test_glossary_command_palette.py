from types import SimpleNamespace

from tradutor_pgn import command_palette


def test_glossary_palette_offers_seven_actions_with_searchable_shortcuts():
    commands = command_palette.glossary_commands()
    assert {command.id for command in commands} >= {
        "new", "save", "search", "preview", "clear_preview", "previous", "next"
    }
    assert all(command.shortcut for command in commands[:7])
    assert [command.id for command in command_palette.filter_commands(commands, "ctrl+n")] == ["new"]
    assert [command.id for command in command_palette.filter_commands(commands, "proxima regra")] == ["next"]


def test_glossary_actions_delegate_to_existing_editor_methods():
    calls = []
    editor = SimpleNamespace(
        new_entry=lambda: calls.append(("new",)),
        save_current=lambda: calls.append(("save",)),
        focus_search=lambda: calls.append(("search",)),
        focus_preview=lambda: calls.append(("preview",)),
        clear_preview_shortcut=lambda: calls.append(("clear",)),
        step_entry=lambda direction: calls.append(("step", direction)),
    )
    for command_id in ("new", "save", "search", "preview", "clear_preview", "previous", "next"):
        assert command_palette.run_glossary_command(editor, command_id) is None
    assert calls == [("new",), ("save",), ("search",), ("preview",), ("clear",),
                     ("step", -1), ("step", 1)]
    assert command_palette.run_glossary_command(editor, "unknown") == "Comando desconhecido."


def test_disabled_save_is_explained_and_rechecked_before_execution():
    calls = []
    state = {"value": "disabled"}
    editor = SimpleNamespace(
        buttons={"Salvar": SimpleNamespace(cget=lambda _: state["value"])},
        save_current=lambda: calls.append("saved"),
    )
    command = next(item for item in command_palette.glossary_commands(editor) if item.id == "save")
    assert command.reason
    assert command_palette.run_glossary_command(editor, "save") == command.reason
    assert calls == []
    state["value"] = "normal"
    assert command_palette.run_glossary_command(editor, "save") is None
    assert calls == ["saved"]


def test_navigation_explains_boundaries_and_rechecks_filtered_list():
    calls = []
    state = SimpleNamespace(filtered_indices=[2, 5], selected_index=2)
    editor = SimpleNamespace(state=state, step_entry=lambda delta: calls.append(delta))
    assert command_palette.run_glossary_command(editor, "previous")
    assert command_palette.run_glossary_command(editor, "next") is None
    state.selected_index = 5
    assert command_palette.run_glossary_command(editor, "next")
    state.filtered_indices = []
    assert command_palette.run_glossary_command(editor, "previous")
    assert command_palette.run_glossary_command(editor, "next")
    state.filtered_indices = [2, 5]
    state.selected_index = None
    assert command_palette.run_glossary_command(editor, "previous") is None
    assert command_palette.run_glossary_command(editor, "next") is None
    assert calls == [1, -1, 1]


def test_more_glossary_actions_delegate_to_existing_workflows():
    actions = {"preview_all": "apply_all_to_preview", "explain": "explain_current_rule",
               "copy_preview": "copy_preview", "clear_filters": "clear_all_filters",
               "backup": "create_backup_now", "export": "export_csv", "import": "import_csv"}
    calls = []
    editor = SimpleNamespace(**{name: (lambda name=name: calls.append(name)) for name in actions.values()})
    for key in actions:
        assert command_palette.run_glossary_command(editor, key) is None
    assert calls == list(actions.values())


def test_palette_exposes_comparison_explanation_and_restore_workflows():
    calls = []
    editor = SimpleNamespace(
        compare_draft_preview=lambda **kwargs: calls.append(("compare", kwargs.get("database", False))),
        show_preview_explanation=lambda: calls.append(("explain",)),
        restore_backup=lambda: calls.append(("restore",)),
    )
    for key in ("compare_sample", "compare_pending", "explain_preview", "restore_backup"):
        assert command_palette.run_glossary_command(editor, key) is None
    assert calls == [("compare", False), ("compare", True), ("explain",), ("restore",)]
