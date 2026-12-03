import json
import importlib.util
from pathlib import Path
import runpy
import sys
from types import ModuleType, SimpleNamespace

import pytest

from tradutor_pgn import build_provider_policy


def test_source_allows_experimental_google(monkeypatch):
    monkeypatch.delattr(build_provider_policy.sys, "frozen", raising=False)
    assert build_provider_policy.provider_enabled("google")
    assert build_provider_policy.provider_enabled("deep-translator")


def test_frozen_build_reads_policy_and_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(build_provider_policy.sys, "frozen", True, raising=False)
    monkeypatch.setattr(build_provider_policy, "__file__", str(tmp_path / "build_provider_policy.py"))
    manifest = tmp_path / "_build_policy.json"
    assert not build_provider_policy.provider_enabled("google")
    assert build_provider_policy.provider_enabled("openai")
    manifest.write_text(json.dumps({"version": 1, "experimental_google": False}), encoding="utf-8")
    assert not build_provider_policy.provider_enabled("google")
    assert not build_provider_policy.provider_enabled("deep-translator")
    manifest.write_text(json.dumps({"version": 1, "experimental_google": True}), encoding="utf-8")
    assert build_provider_policy.provider_enabled("google")
    manifest.write_text('{"version": 1, "experimental_google": "yes"}', encoding="utf-8")
    assert not build_provider_policy.provider_enabled("google")


@pytest.mark.parametrize("provider", ["google", "deep-translator"])
def test_selection_rejects_experimental_provider_before_consent(monkeypatch, provider):
    from types import SimpleNamespace
    from tradutor_pgn import app_actions
    monkeypatch.setattr(app_actions, "configured_providers", lambda: [])
    monkeypatch.setattr(app_actions, "load_settings", lambda: {})
    monkeypatch.setattr(app_actions, "ask_translation_provider", lambda *_: provider)
    monkeypatch.setattr(app_actions, "provider_enabled", lambda provider: False)
    consent = []
    monkeypatch.setattr(app_actions, "confirm_unofficial_google", lambda *_: consent.append(True))
    monkeypatch.setattr(app_actions.messagebox, "showerror", lambda *_args, **_kwargs: None)
    app = SimpleNamespace(translation_provider="google")
    assert app_actions.choose_translation_provider(app) is None
    assert consent == []


@pytest.mark.parametrize("provider", ["google", "deep-translator"])
def test_worker_refuses_disabled_provider_before_database_or_network(tmp_path, monkeypatch, provider):
    from helpers import FakeApp
    from tradutor_pgn import translation_worker
    app = FakeApp(str(tmp_path / "db.sqlite"))
    monkeypatch.setattr(translation_worker, "provider_enabled", lambda provider: False)
    calls = []
    monkeypatch.setattr(translation_worker, "initialize_database", lambda *_: calls.append("db"))
    monkeypatch.setattr(translation_worker, "translate_text", lambda *_args, **_kwargs: calls.append("network"))
    translation_worker.run_translation(app, str(tmp_path / "game.pgn"), "pt", False, provider=provider)
    assert calls == []


@pytest.mark.parametrize("args,expected", [(["--so-exe"], "0"),
                                           (["--so-exe", "--sem-google-experimental"], "1")])
def test_delivery_script_passes_build_flag_to_pyinstaller(monkeypatch, args, expected):
    path = Path(__file__).resolve().parents[1] / "instalador" / "gerar-entregas.py"
    spec = importlib.util.spec_from_file_location("gerar_entregas_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []
    monkeypatch.setattr(module.shutil, "which", lambda _name: "uv")
    monkeypatch.setattr(module.os.path, "isfile", lambda _path: True)
    monkeypatch.setattr(module, "_rodar", lambda name, command, env=None: calls.append((name, command, env)))
    # Os recursos offline do LanguageTool tem os proprios testes de empacotamento.
    monkeypatch.setattr(module, "validate_bundle", lambda *_a, **_k: None)
    monkeypatch.setattr(module, "validate_distribution", lambda *_a, **_k: None)
    assert module.main(args) == 0
    assert calls[0][2]["PGN_BUILD_DISABLE_EXPERIMENTAL_GOOGLE"] == expected


@pytest.mark.parametrize("flag,enabled", [("0", True), ("1", False)])
def test_spec_embeds_selected_policy_in_package(tmp_path, monkeypatch, flag, enabled):
    spec_path = Path(__file__).resolve().parents[1] / "PGN_Tradutor_Pro.spec"
    monkeypatch.chdir(tmp_path)
    (tmp_path / "tradutor_pgn").mkdir()
    (tmp_path / "tradutor_pgn" / "__init__.py").write_text('__version__ = "1.2.3"', encoding="utf-8")
    (tmp_path / "ferramentas").mkdir()
    (tmp_path / "ferramentas" / "preparar_languagetool.py").write_text(
        "def bundle_datas(_vendor):\n    return []\n", encoding="utf-8")
    monkeypatch.setenv("PGN_BUILD_DISABLE_EXPERIMENTAL_GOOGLE", flag)
    hooks = ModuleType("PyInstaller.utils.hooks")
    hooks.collect_all = lambda _package: ([], [], [])
    monkeypatch.setitem(sys.modules, "PyInstaller", ModuleType("PyInstaller"))
    monkeypatch.setitem(sys.modules, "PyInstaller.utils", ModuleType("PyInstaller.utils"))
    monkeypatch.setitem(sys.modules, "PyInstaller.utils.hooks", hooks)
    captured = []
    def analysis(*_args, **kwargs):
        captured.extend(kwargs["datas"])
        return SimpleNamespace(pure=[], scripts=[], binaries=[], datas=[])
    runpy.run_path(str(spec_path), init_globals={"Analysis": analysis, "PYZ": lambda *_a: None,
                                                "EXE": lambda *_a, **_k: None,
                                                "COLLECT": lambda *_a, **_k: None})
    policy_file = tmp_path / "build" / "_build_policy.json"
    assert json.loads(policy_file.read_text(encoding="utf-8")) == {"version": 1, "experimental_google": enabled}
    assert (str(Path("build") / "_build_policy.json"), "tradutor_pgn") in captured
