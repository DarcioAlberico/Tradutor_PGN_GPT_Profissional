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
    from pathlib import Path

    class Vigia:
        """Anota a thread que coleta o ciclo: o gc chama `__del__` antes de
        soltar o Tcl, entao a linha existe mesmo quando o Tcl aborta."""

        def __del__(self):
            principal = threading.current_thread() is threading.main_thread()
            with open(Path(__file__).with_name("coletas.txt"), "a") as saida:
                saida.write("principal\\n" if principal else "trabalho\\n")

    def test_a_window_test_leaves_its_root_in_a_cycle():
        root = tk.Tk()
        root.withdraw()
        root.ciclo = root
        root.vigia = Vigia()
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
        root.vigia = Vigia()
        root.destroy()
        del root
        thread = threading.Thread(target=_alocar)
        thread.start()
        thread.join()
''')


def _rodar(tmp_path, *plugin):
    """O resultado do pytest e as threads que coletaram os ciclos, em ordem."""
    (tmp_path / "test_cenario.py").write_text(CENARIO, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(TESTS)}
    resultado = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *plugin,
         str(tmp_path / "test_cenario.py")],
        capture_output=True, text=True, env=env, cwd=tmp_path, timeout=120,
    )
    coletas = tmp_path / "coletas.txt"
    return resultado, coletas.read_text().split() if coletas.exists() else []


@pytest.mark.gui
def test_the_guard_collects_every_window_on_the_main_thread(tmp_path):
    resultado, coletas = _rodar(tmp_path, "-p", "tk_gc_guard")
    assert resultado.returncode == 0, resultado.stdout + resultado.stderr
    assert "3 passed" in resultado.stdout
    assert coletas == ["principal", "principal"]


@pytest.mark.gui
def test_without_the_guard_a_worker_thread_collects_a_window(tmp_path):
    """O controle: sem o plugin, uma thread de trabalho destroi uma janela. Se
    um dia ele passar a falhar, o teste de cima deixou de provar alguma coisa.
    Nao se exige que o processo morra: abortar ou nao depende do Tcl de cada
    instalacao (o do runner do GitHub sobrevive)."""
    _resultado, coletas = _rodar(tmp_path)
    assert "trabalho" in coletas


def test_the_suite_loads_the_guard():
    conftest = (TESTS / "conftest.py").read_text(encoding="utf-8")
    assert '"tk_gc_guard"' in conftest
