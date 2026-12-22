"""O lixo de Tk de um teste nunca pode ser coletado por uma thread de trabalho.

Cada teste de janela cria a sua raiz `Tk`. Se ela sobra num ciclo de
referencias, quem a destroi e a proxima coleta de lixo — e a coleta roda na
thread que estiver alocando. Numa thread do assistente de escrita, o Tcl aborta
o processo inteiro ("Tcl_AsyncDelete: async handler deleted by the wrong
thread", excecao 0x80000003 no Windows): a suite morria a 92% sem dizer qual
teste falhou. O plugin `tk_gc_guard` desliga a coleta automatica e coleta na
thread principal ao fim de cada teste: o ciclo pode morrer dentro do proprio
teste, enquanto uma thread dele aloca, e coletar so entre testes nao basta.
"""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent

CENARIO = textwrap.dedent('''
    import gc
    import threading
    import tkinter as tk

    def test_a_window_test_leaves_its_root_in_a_cycle():
        root = tk.Tk()
        root.withdraw()
        root.ciclo = root
        root.destroy()

    def test_a_worker_thread_then_runs_the_garbage_collector():
        thread = threading.Thread(target=gc.collect)
        thread.start()
        thread.join()

    def _alocar():
        # A coleta automatica dispara na thread que aloca: nenhuma chamada
        # explicita a gc.collect.
        guardados = []
        for _ in range(200_000):
            guardados.append([])

    def test_the_cycle_dies_while_a_worker_of_the_same_test_allocates():
        root = tk.Tk()
        root.withdraw()
        root.ciclo = root
        root.destroy()
        del root
        thread = threading.Thread(target=_alocar)
        thread.start()
        thread.join()
''')


def _rodar(tmp_path, *plugin):
    (tmp_path / "test_cenario.py").write_text(CENARIO, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(TESTS)}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *plugin,
         str(tmp_path / "test_cenario.py")],
        capture_output=True, text=True, env=env, cwd=tmp_path, timeout=120,
    )


@pytest.mark.gui
def test_the_guard_keeps_the_process_alive(tmp_path):
    resultado = _rodar(tmp_path, "-p", "tk_gc_guard")
    assert resultado.returncode == 0, resultado.stdout + resultado.stderr
    assert "3 passed" in resultado.stdout


@pytest.mark.gui
def test_without_the_guard_the_scenario_kills_the_process(tmp_path):
    """O controle: sem o plugin, o mesmo cenario derruba o processo. Se um dia
    ele passar, o teste de cima deixou de provar alguma coisa."""
    resultado = _rodar(tmp_path)
    assert "3 passed" not in resultado.stdout


def test_the_suite_loads_the_guard():
    conftest = (TESTS / "conftest.py").read_text(encoding="utf-8")
    assert '"tk_gc_guard"' in conftest
