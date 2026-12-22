"""Plugin do pytest: um dialogo nativo aberto por um teste falha na hora.

`messagebox` e `filedialog` passam todos por `commondialog.Dialog.show`, que
espera alguem clicar. Numa suite ninguem clica, e ela para para sempre sem dizer
por que. Ver tests/test_native_dialog_guard.py.

Os testes que esperam um dialogo ja substituem o `messagebox` do modulo que o
abre, e nunca chegam aqui. Levantar nao basta: o relator de erros do app engole
o que vier da caixa de erro (de proposito), entao a tentativa tambem fica
anotada e falha o teste ao fim da fase.
"""

import traceback
from tkinter import commondialog

import pytest

_abertos = []


class NativeDialogOpened(AssertionError):
    pass


def _recusar(self, **options):
    opcoes = {**self.options, **options}
    # Dentro do relator de erros do Tk a excecao do callback ainda esta ativa:
    # e ela, e nao a caixa, que explica a falha.
    causa = traceback.format_exc()
    if causa.startswith("NoneType"):
        causa = "".join(traceback.format_stack(limit=12)[:-1])
    mensagem = (
        f"dialogo nativo aberto num teste: {self.command} "
        f"{opcoes.get('title')!r} {opcoes.get('message')!r}\n{causa}"
    )
    _abertos.append(mensagem)
    raise NativeDialogOpened(mensagem)


commondialog.Dialog.show = _recusar


def _conferir():
    abertos = _abertos[:]
    _abertos.clear()
    if abertos:
        raise NativeDialogOpened("\n".join(abertos))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    try:
        resultado = yield
    except BaseException as erro:
        # O teste ja falhou por conta propria; a tentativa entra como nota.
        for mensagem in _abertos:
            if mensagem not in str(erro):
                erro.add_note(mensagem)
        _abertos.clear()
        raise
    _conferir()
    return resultado


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item):
    resultado = yield
    _conferir()
    return resultado
