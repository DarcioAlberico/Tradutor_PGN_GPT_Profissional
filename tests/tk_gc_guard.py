"""Plugin do pytest: a coleta de lixo da suite so roda na thread principal.

Uma raiz `Tk` que sobra num ciclo de referencias so morre na proxima coleta de
lixo, e a coleta automatica roda na thread que estiver alocando. Se for uma
thread de trabalho, o Tcl aborta o processo ("Tcl_AsyncDelete: async handler
deleted by the wrong thread"). Ver tests/test_tk_gc_guard.py.

Coletar so depois dos testes que criam janela nao basta: o ciclo pode nascer e
ser coletado dentro do mesmo teste, enquanto uma thread do proprio teste aloca
(foi assim que a suite morreu em test_translation_library_window). Por isso a
coleta automatica fica desligada durante a sessao, e o plugin coleta aqui, na
thread principal, ao fim de cada teste. `gc.collect()` chamado explicitamente
continua funcionando.

A coleta completa custa ~80 ms com o heap da suite; feita a cada teste, ela
quadruplicava o tempo dos testes de banco. A seguranca nao depende de quando a
thread principal coleta, so de nenhuma outra coletar: as geracoes jovens saem a
cada teste, e a coleta completa roda depois de um teste que criou janela (para
a raiz morrer logo) e a cada `COMPLETA_A_CADA` testes (para a memoria nao
crescer).
"""

import gc
import tkinter

import pytest

COMPLETA_A_CADA = 200

_estava_ligado = gc.isenabled()
_raizes_criadas = 0
_testes_desde_a_completa = 0
_init_original = tkinter.Tk.__init__


def _init_contando(self, *args, **kwargs):
    global _raizes_criadas
    _raizes_criadas += 1
    _init_original(self, *args, **kwargs)


tkinter.Tk.__init__ = _init_contando


def pytest_configure(config):
    gc.disable()


def pytest_unconfigure(config):
    if _estava_ligado:
        gc.enable()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item, nextitem):
    global _testes_desde_a_completa
    antes = _raizes_criadas
    try:
        return (yield)
    finally:
        # Depois do protocolo inteiro: a desmontagem ja soltou a instancia do
        # teste, que e quem ainda segurava `self.root`.
        _testes_desde_a_completa += 1
        if _raizes_criadas != antes or _testes_desde_a_completa >= COMPLETA_A_CADA:
            gc.collect()
            _testes_desde_a_completa = 0
        else:
            gc.collect(1)
