"""O lancador da area de trabalho oculta, rodando um Python filho de verdade.

Nada aparece na tela: o filho nasce na area oculta e so escreve no log que o
lancador repassa. O que se confere e o que quem chama ve — a saida, o codigo
de saida, o ambiente do filho — e que o log temporario nao fica para tras.
"""

import io
import os
import sys

import pytest

from ferramentas import rodar_oculto

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="area de trabalho do Windows")


class Saida(io.StringIO):
    def __init__(self):
        super().__init__()
        self.descargas = 0

    def flush(self):
        self.descargas += 1


@pytest.fixture
def logs(monkeypatch):
    criados = []
    original = rodar_oculto.tempfile.NamedTemporaryFile

    def registrar(*args, **kwargs):
        arquivo = original(*args, **kwargs)
        criados.append((arquivo.name, kwargs))
        return arquivo

    monkeypatch.setattr(rodar_oculto.tempfile, "NamedTemporaryFile", registrar)
    return criados


def test_output_and_exit_code_come_back_and_the_log_is_removed(logs):
    saida = Saida()
    programa = ("import os, sys, time; print('primeira', flush=True); time.sleep(0.5); "
                "print('peão', os.environ['PYTHONUNBUFFERED'], os.environ['PYTHONIOENCODING']); "
                "print('erro', file=sys.stderr); sys.exit(3)")
    codigo = rodar_oculto.rodar_oculto([sys.executable, "-c", programa], saida=saida)
    assert codigo == 3
    assert saida.getvalue().splitlines() == ["primeira", "peão 1 utf-8", "erro"]
    assert saida.descargas >= 2
    assert len(logs) == 1
    nome, opcoes = logs[0]
    assert opcoes == {"prefix": "rodar-oculto-", "suffix": ".log", "delete": False}
    assert not os.path.exists(nome)


def test_a_relative_program_with_forward_slashes_is_found():
    relativo = os.path.relpath(sys.executable).replace("\\", "/")
    saida = Saida()
    codigo = rodar_oculto.rodar_oculto([relativo, "-c", "print('ok')"], saida=saida)
    assert (codigo, saida.getvalue()) == (0, "ok\n")


def test_a_silent_command_writes_nothing():
    saida = Saida()
    assert rodar_oculto.rodar_oculto([sys.executable, "-c", "pass"], saida=saida) == 0
    assert (saida.getvalue(), saida.descargas) == ("", 0)


def test_a_program_that_cannot_start_raises_and_leaves_no_log(logs):
    with pytest.raises(OSError):
        rodar_oculto.rodar_oculto(["Z:/nao/existe/programa.exe"], saida=Saida())
    assert not os.path.exists(logs[0][0])


def test_main_strips_the_separator_and_passes_the_area(monkeypatch):
    chamadas = []
    monkeypatch.setattr(rodar_oculto, "rodar_oculto", lambda comando, area: chamadas.append((comando, area)) or 7)
    assert rodar_oculto.main(["--area", "Outra", "--", "prog", "-x"]) == 7
    assert rodar_oculto.main(["prog"]) == 7
    assert chamadas == [(["prog", "-x"], "Outra"), (["prog"], rodar_oculto.AREA_PADRAO)]


def test_main_without_a_command_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as erro:
        rodar_oculto.main(["--"])
    assert erro.value.code == 2
    assert "informe o comando depois de --" in capsys.readouterr().err


def test_main_outside_windows_points_to_xvfb(monkeypatch, capsys):
    monkeypatch.setattr(rodar_oculto.sys, "platform", "linux")
    assert rodar_oculto.main(["--", "prog"]) == 2
    assert "xvfb-run" in capsys.readouterr().err
