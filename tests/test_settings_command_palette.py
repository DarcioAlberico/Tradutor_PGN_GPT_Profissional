from types import SimpleNamespace

from tradutor_pgn.command_palette import settings_commands, run_settings_command


def test_settings_palette_dispatches_seven_actions_and_rechecks_busy_state():
    calls = []
    state = {"value": "normal"}
    button = SimpleNamespace(cget=lambda _: state["value"])
    methods = ("save", "save_google_limits", "test_libre_instance", "test_credentials",
               "open_data_dir", "forget_provider_consents")
    editor = SimpleNamespace(libre_test_button=button, btn_test_keys=button, google_quota_save_button=button,
                             win=SimpleNamespace(destroy=lambda: calls.append("close")),
                             **{name: (lambda name=name: calls.append(name)) for name in methods})
    assert len(settings_commands(editor)) == 18
    for item in settings_commands(editor)[:7]:
        assert run_settings_command(editor, item.id) is None
    assert calls == list(methods) + ["close"]
    state["value"] = "disabled"
    assert run_settings_command(editor, "test_libre")
    assert run_settings_command(editor, "test_keys")
    assert run_settings_command(editor, "limits")
    assert len(calls) == 7


def test_settings_sections_can_be_reached_from_palette():
    calls = []
    button = SimpleNamespace(cget=lambda _: "normal")
    window = SimpleNamespace(libre_test_button=button, btn_test_keys=button,
                             google_quota_save_button=button, show_section=calls.append)
    for number in (0, 1, 2, 3, 4, 6, 7, 9, 10):
        assert run_settings_command(window, f"section_{number}") is None
    assert calls == [0, 1, 2, 3, 4, 6, 7, 9, 10]
