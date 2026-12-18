"""Plugin do pytest: o lixo de Tk de cada teste e coletado na thread principal.

Uma raiz `Tk` que sobra num ciclo de referencias so morre na proxima coleta de
lixo, e a coleta roda na thread que estiver alocando. Se for uma thread de
trabalho, o Tcl aborta o processo ("Tcl_AsyncDelete: async handler deleted by
the wrong thread"). Ver tests/test_tk_gc_guard.py.

Conta as raizes criadas e, depois da desmontagem de um teste que criou alguma,
roda `gc.collect()` aqui, na thread principal. Testes que nao criam janela nao
pagam a coleta.
"""

import gc
import tkinter

import pytest

_raizes_criadas = 0
_init_original = tkinter.Tk.__init__


def _init_contando(self, *args, **kwargs):
    global _raizes_criadas
    _raizes_criadas += 1
    _init_original(self, *args, **kwargs)


tkinter.Tk.__init__ = _init_contando


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item, nextitem):
    antes = _raizes_criadas
    try:
        return (yield)
    finally:
        # Depois do protocolo inteiro: a desmontagem ja soltou a instancia do
        # teste, que e quem ainda segurava `self.root`.
        if _raizes_criadas != antes:
            gc.collect()
