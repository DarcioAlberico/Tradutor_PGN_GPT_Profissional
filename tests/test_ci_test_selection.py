import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_gui_marker_selects_window_tests_in_every_test_module():
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-m", "gui",
         "tests/test_command_palette_window.py", "tests/test_glossary_command_palette_window.py",
         "tests/test_translation_editor_palette_window.py", "tests/test_translation_library_window.py",
         "tests/test_background_task.py", "tests/test_gui_harness.py",
         "tests/test_editor_windows.py::CallbackErrorHookTests",
         "tests/test_dependency_consistency.py"],
        cwd=ROOT, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    for module in ("test_command_palette_window.py", "test_glossary_command_palette_window.py",
                   "test_translation_editor_palette_window.py", "test_translation_library_window.py",
                   "test_background_task.py", "test_gui_harness.py", "CallbackErrorHookTests"):
        assert module in result.stdout
    assert "test_dependency_consistency.py::" not in result.stdout
