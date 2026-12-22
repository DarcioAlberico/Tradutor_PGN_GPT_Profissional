"""Um dialogo nativo aberto por um teste e uma falha, nunca uma espera.

`messagebox` e `filedialog` esperam alguem clicar. Na area de trabalho oculta (e
no CI) ninguem clica: a suite parou sete horas num `showerror` que o relator de
erros do app abriu porque um callback do teste levantou, e a excecao original
nunca apareceu. O plugin `native_dialog_guard` recusa o dialogo e falha o teste
mostrando o que o abriu.
"""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent

CENARIO = textwrap.dedent('''
    import tkinter as tk
    from tkinter import filedialog, messagebox

    from tradutor_pgn.window_utils import install_callback_error_reporter

    def _raiz():
        root = tk.Tk()
        root.withdraw()
        return root

    def test_the_app_error_reporter_opens_a_box():
        root = _raiz()
        install_callback_error_reporter(root)
        def explode():
            raise KeyError("causa original")
        root.after(1, explode)
        root.after(50, root.quit)
        root.mainloop()
        root.destroy()

    def test_a_file_picker():
        root = _raiz()
        try:
            filedialog.askopenfilename(parent=root)
        finally:
            root.destroy()

    def test_no_dialog_at_all():
        root = _raiz()
        root.update()
        root.destroy()

    def test_a_patched_dialog_is_fine(monkeypatch):
        monkeypatch.setattr(messagebox, "showerror", lambda *a, **k: "ok")
        assert messagebox.showerror("t", "m") == "ok"
''')


@pytest.mark.gui
def test_a_native_dialog_fails_the_test_and_shows_what_opened_it(tmp_path):
    (tmp_path / "test_cenario.py").write_text(CENARIO, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(TESTS), str(TESTS.parent)])}
    resultado = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "-p", "native_dialog_guard", str(tmp_path / "test_cenario.py")],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, cwd=tmp_path, timeout=60,
    )
    assert "2 failed, 2 passed" in resultado.stdout, resultado.stdout + resultado.stderr
    assert "FAILED test_cenario.py::test_the_app_error_reporter_opens_a_box" in resultado.stdout
    assert "KeyError: 'causa original'" in resultado.stdout
    assert "FAILED test_cenario.py::test_a_file_picker" in resultado.stdout


def test_the_suite_loads_the_guard():
    conftest = (TESTS / "conftest.py").read_text(encoding="utf-8")
    assert '"native_dialog_guard"' in conftest
