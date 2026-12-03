from types import SimpleNamespace

from tradutor_pgn import command_palette


def test_seven_additional_curation_commands_respect_current_availability():
    calls = []
    states = {name: "normal" for name in ("previous", "next", "ignored", "deferred", "create")}
    def button(name):
        return SimpleNamespace(cget=lambda _: states[name])
    window = SimpleNamespace(
        current_item=lambda: None,
        btn_example=button("create"), btn_example_history=button("create"),
        btn_ignore=button("create"), btn_suggest=button("create"), btn_defer=button("create"),
        btn_previous=button("previous"), btn_next=button("next"),
        btn_restore_ignored=button("ignored"), btn_restore_deferred=button("deferred"),
        btn_create=button("create"),
        page_shortcut=lambda page: calls.append(page),
        restore_all_ignored=lambda: calls.append("ignored"),
        restore_all_deferred=lambda: calls.append("deferred"),
        create_automatic_rule=lambda: calls.append("create"),
    )
    commands = {item.id: item for item in command_palette.curation_commands(window)}
    for name in ("previous_page", "next_page", "first_page", "last_page", "restore_ignored", "restore_deferred"):
        assert commands[name].reason is None
        assert command_palette.run_curation_command(window, name) is None
    assert calls == ["previous", "next", "first", "last", "ignored", "deferred"]
    assert commands["automatic"].reason
    states["next"] = "disabled"
    states["deferred"] = "disabled"
    assert command_palette.run_curation_command(window, "last_page")
    assert command_palette.run_curation_command(window, "restore_deferred")
    window.current_item = lambda: {"old": "a", "new": "b"}
    assert command_palette.run_curation_command(window, "automatic") is None
    states["create"] = "disabled"
    assert command_palette.run_curation_command(window, "automatic")
    assert calls[-1] == "create"


def test_curation_palette_delegates_and_searches_by_shortcut():
    calls = []
    enabled = SimpleNamespace(cget=lambda _: "normal")
    names = ("focus_search", "clear_candidate_filters", "copy_candidate", "copy_candidate_summary", "copy_filtered_summary", "copy_filtered_pairs",
             "show_example", "show_example_history", "toggle_ignored", "create_suggestion_rule", "toggle_deferred",
             "restore_all_ignored", "restore_all_deferred", "create_automatic_rule")
    window = SimpleNamespace(
        current_item=lambda: {"old": "a", "new": "b"},
        btn_example=enabled, btn_example_history=enabled, btn_ignore=enabled, btn_suggest=enabled, btn_defer=enabled,
        btn_previous=enabled, btn_next=enabled, btn_restore_ignored=enabled, btn_restore_deferred=enabled,
        btn_create=enabled, page_shortcut=lambda page: calls.append(page),
        **{name: lambda name=name: calls.append(name) for name in names},
    )
    commands = command_palette.curation_commands(window)
    assert [item.id for item in command_palette.filter_commands(commands, "ctrl+f")] == ["search"]
    for item in commands:
        assert command_palette.run_curation_command(window, item.id) is None
    assert calls == list(names[:11]) + ["previous", "next", "first", "last"] + list(names[11:])


def test_curation_palette_rechecks_unavailable_actions():
    state = {"value": "normal"}
    button = SimpleNamespace(cget=lambda _: state["value"])
    window = SimpleNamespace(current_item=lambda: {"old": "a", "new": "b"},
                             btn_example=button, btn_example_history=button,
                             btn_ignore=button, btn_suggest=button, btn_defer=button,
                             btn_previous=button, btn_next=button, btn_restore_ignored=button,
                             btn_restore_deferred=button, btn_create=button)
    assert next(item for item in command_palette.curation_commands(window) if item.id == "suggest").reason is None
    state["value"] = "disabled"
    assert command_palette.run_curation_command(window, "suggest")
