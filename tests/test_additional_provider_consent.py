from types import SimpleNamespace
from unittest.mock import Mock
import sqlite3

import pytest

from tradutor_pgn import app_actions, app_paths
from tradutor_pgn.provider_consent import ConsentStore


@pytest.fixture
def chooser(tmp_path, monkeypatch):
    monkeypatch.setenv(app_paths.DATA_DIR_ENV, str(tmp_path))
    monkeypatch.setattr(app_actions, "configured_providers", lambda: ["anthropic", "openai", "deepseek"])
    monkeypatch.setattr(app_actions, "anthropic_sdk_available", lambda: True)
    monkeypatch.setattr(app_actions, "write_main_window_settings", lambda *_: None)
    monkeypatch.setattr(app_actions, "load_settings", lambda: {})
    monkeypatch.setattr(app_actions.messagebox, "showerror", lambda *a, **k: None)
    monkeypatch.setattr(app_actions.messagebox, "askyesnocancel", Mock(side_effect=AssertionError("diálogo ambíguo")))
    return SimpleNamespace(translation_provider="google")


@pytest.mark.parametrize("provider", ["anthropic", "openai", "deepseek", "libretranslate"])
def test_decline_blocks_each_additional_provider(chooser, monkeypatch, provider):
    monkeypatch.setattr(app_actions, "ask_translation_provider", lambda *_: provider)
    monkeypatch.setattr(app_actions.messagebox, "askyesno", lambda *a, **k: False)
    assert app_actions.choose_translation_provider(chooser) is None
    assert chooser.translation_provider == "google"


def test_consent_once_prompts_again_without_writing(chooser, monkeypatch, tmp_path):
    monkeypatch.setattr(app_actions, "ask_translation_provider", lambda *_: "openai")
    prompt = Mock(side_effect=[True, False, True, False])
    monkeypatch.setattr(app_actions.messagebox, "askyesno", prompt)
    assert app_actions.choose_translation_provider(chooser) == "openai"
    assert app_actions.choose_translation_provider(chooser) == "openai"
    assert prompt.call_count == 4
    assert not (tmp_path / "provider-consent.db").exists()


def test_remembered_consent_is_separate_for_each_provider(chooser, monkeypatch):
    choice = ["openai"]
    prompt = Mock(return_value=True)
    monkeypatch.setattr(app_actions, "ask_translation_provider", lambda *_: choice[0])
    monkeypatch.setattr(app_actions.messagebox, "askyesno", prompt)
    assert app_actions.choose_translation_provider(chooser) == "openai"
    assert app_actions.choose_translation_provider(chooser) == "openai"
    choice[0] = "deepseek"
    assert app_actions.choose_translation_provider(chooser) == "deepseek"
    assert prompt.call_count == 4


def test_failed_save_blocks_remembered_consent(chooser, monkeypatch):
    monkeypatch.setattr(app_actions, "ask_translation_provider", lambda *_: "openai")
    monkeypatch.setattr(app_actions.messagebox, "askyesno", lambda *a, **k: True)
    monkeypatch.setattr(ConsentStore, "accept_if_unchanged", Mock(side_effect=OSError("secret")))
    assert app_actions.choose_translation_provider(chooser) is None


def test_corrupt_consent_database_blocks_new_providers_without_prompt(chooser, monkeypatch, tmp_path):
    path = tmp_path / "provider-consent.db"
    path.write_bytes(b"corrupted")
    monkeypatch.setattr(app_actions, "ask_translation_provider", lambda *_: "openai")
    prompt = Mock(return_value=True)
    monkeypatch.setattr(app_actions.messagebox, "askyesno", prompt)
    assert app_actions.choose_translation_provider(chooser) is None
    prompt.assert_not_called()
    assert path.read_bytes() == b"corrupted"


def test_libre_new_endpoint_requires_new_confirmation(chooser, monkeypatch):
    selected = [{"libretranslate": {"url": "https://first.example"}}]
    monkeypatch.setattr(app_actions, "load_settings", lambda: selected[0])
    monkeypatch.setattr(app_actions, "ask_translation_provider", lambda *_: "libretranslate")
    prompt = Mock(return_value=True)
    monkeypatch.setattr(app_actions.messagebox, "askyesno", prompt)
    assert app_actions.choose_translation_provider(chooser) == "libretranslate"
    assert chooser._consented_libre_url == "https://first.example"
    selected[0] = {"libretranslate": {"url": "https://second.example"}}
    assert app_actions.choose_translation_provider(chooser) == "libretranslate"
    assert chooser._consented_libre_url == "https://second.example"
    assert prompt.call_count == 4


def test_revocation_removes_remembered_consent_without_removing_database(tmp_path):
    path = tmp_path / "provider-consent.db"
    store = ConsentStore(path)
    store.accept("privacy-v1:openai", 1)
    store.accept("google", 1)
    store.revoke_all()
    assert path.exists()
    assert not store.accepted("privacy-v1:openai", 1)
    assert not store.accepted("google", 1)


def test_revocation_creates_generation_even_when_database_was_missing(tmp_path):
    path = tmp_path / "missing.db"
    store = ConsentStore(path)
    accepted, generation = store.snapshot("privacy-v1:openai", 1)
    assert not accepted
    store.revoke_all()
    with pytest.raises(app_actions.ConsentChanged):
        store.accept_if_unchanged("privacy-v1:openai", 1, generation)
    assert not store.accepted("privacy-v1:openai", 1)


def test_revocation_rejects_corrupted_database_without_overwrite(tmp_path):
    path = tmp_path / "provider-consent.db"
    path.write_bytes(b"unreadable")
    with pytest.raises(sqlite3.DatabaseError):
        ConsentStore(path).revoke_all()
    assert path.read_bytes() == b"unreadable"


def test_consent_answer_after_revocation_does_not_restore_old_choice(chooser, monkeypatch):
    monkeypatch.setattr(app_actions, "ask_translation_provider", lambda *_: "openai")
    store = ConsentStore(app_paths.data_path("provider-consent.db"))
    def prompt(_title, _message, **_kwargs):
        store.revoke_all()
        return True
    monkeypatch.setattr(app_actions.messagebox, "askyesno", prompt)
    assert app_actions.choose_translation_provider(chooser) is None
    assert not store.accepted("privacy-v1:openai", 1)


def test_missing_generation_row_is_not_silently_recreated(tmp_path):
    path = tmp_path / "consents.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE consents (provider TEXT PRIMARY KEY, version INTEGER NOT NULL)")
        conn.execute("CREATE TABLE consent_metadata (id INTEGER PRIMARY KEY, generation INTEGER NOT NULL)")
    store = ConsentStore(path)
    with pytest.raises(ValueError):
        store.accept_if_unchanged("privacy-v1:openai", 1, 0)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT count(*) FROM consent_metadata").fetchone()[0] == 0


def test_disabled_or_unconfigured_provider_stops_before_any_prompt(chooser, monkeypatch):
    errors = []
    prompt = Mock(return_value=True)
    monkeypatch.setattr(app_actions.messagebox, "showerror", lambda *a, **k: errors.append(a))
    monkeypatch.setattr(app_actions.messagebox, "askyesno", prompt)
    monkeypatch.setattr(app_actions, "ask_translation_provider", lambda *_: "openai")
    monkeypatch.setattr(app_actions, "provider_enabled", lambda provider: provider != "openai")
    assert app_actions.choose_translation_provider(chooser) is None
    assert errors == [("Motor de tradução", "Este motor está desabilitado nesta distribuição.")]
    monkeypatch.setattr(app_actions, "provider_enabled", lambda _provider: True)
    monkeypatch.setattr(app_actions, "configured_providers", lambda: ["anthropic"])
    assert app_actions.choose_translation_provider(chooser) is None
    assert len(errors) == 1
    monkeypatch.setattr(app_actions, "ask_translation_provider", lambda *_: "anthropic")
    monkeypatch.setattr(app_actions, "anthropic_sdk_available", lambda: False)
    assert app_actions.choose_translation_provider(chooser) is None
    assert errors[1][0] == "Motor de tradução"
    assert "uv sync --extra llm" in errors[1][1]
    prompt.assert_not_called()
    assert chooser.translation_provider == "google"


def test_privacy_notice_names_the_endpoint_each_provider_sends_to(chooser, monkeypatch):
    seen = []

    def notice(provider, endpoint):
        seen.append((provider, endpoint))
        return SimpleNamespace(key=provider, message="aviso", endpoint=f"normalizado:{endpoint}")

    monkeypatch.setattr(app_actions, "notice_for", notice)
    monkeypatch.setattr(app_actions, "confirm_provider_privacy", lambda _app, _notice: True)
    monkeypatch.setattr(app_actions, "configured_providers", lambda: ["local_cli"])
    monkeypatch.setattr(app_actions, "provider_enabled", lambda _provider: True)
    monkeypatch.setattr(app_actions, "load_settings",
                        lambda: {"libretranslate": "estragado", "llm": {"local_cli_command": "ollama run x"}})
    for provider in ("libretranslate", "local_cli"):
        monkeypatch.setattr(app_actions, "ask_translation_provider", lambda *_, chosen=provider: chosen)
        assert app_actions.choose_translation_provider(chooser) == provider
    assert seen == [("libretranslate", app_actions.DEFAULT_URL), ("local_cli", "ollama run x")]
    assert chooser._consented_libre_url == f"normalizado:{app_actions.DEFAULT_URL}"
    assert chooser.translation_provider == "local_cli"


def test_invalid_endpoint_and_unsaved_choice(chooser, monkeypatch):
    errors = []
    monkeypatch.setattr(app_actions.messagebox, "showerror", lambda *a, **k: errors.append(a))
    monkeypatch.setattr(app_actions, "ask_translation_provider", lambda *_: "libretranslate")
    monkeypatch.setattr(app_actions, "load_settings", lambda: {"libretranslate": {"url": "ftp://user:senha@x"}})
    prompt = Mock(return_value=True)
    monkeypatch.setattr(app_actions.messagebox, "askyesno", prompt)
    assert app_actions.choose_translation_provider(chooser) is None
    assert errors == [("Privacidade", "O endereço do provedor é inválido. A tradução não foi iniciada.")]
    prompt.assert_not_called()

    def refuse(_values):
        raise OSError("disco cheio")

    monkeypatch.setattr(app_actions, "write_main_window_settings", refuse)
    monkeypatch.setattr(app_actions, "load_settings", lambda: {})
    assert app_actions.choose_translation_provider(chooser) == "libretranslate"
    assert chooser.translation_provider == "libretranslate"