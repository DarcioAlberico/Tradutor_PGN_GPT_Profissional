"""O zip portatil, montado de uma distribuicao minuscula em `tmp_path`.

A recusa de chaves, bancos e marcadores em `dist/` ja esta em `test_settings.py`
e `test_languagetool_packaging.py`; aqui fica o que sai quando a pasta e valida.
"""

import importlib.util
from pathlib import Path
import zipfile

import pytest

# O fixture vem junto de proposito: e ele que tira a aprovacao sintetica de `recursos/`.
from test_languagetool_packaging import bundle, synthetic_approval_authority  # noqa: F401

ROTEIRO = Path(__file__).resolve().parents[1] / "instalador" / "empacotar-portatil.py"


@pytest.fixture
def portatil(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("empacotar_portatil_sob_teste", ROTEIRO)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "PGN_Tradutor_Pro.exe").write_bytes(b"MZ programa")
    bundle(tmp_path).rename(dist / "_internal")
    monkeypatch.setattr(module, "DIST", str(dist))
    monkeypatch.setattr(module, "SAIDA", str(tmp_path / "saida"))
    return module


def test_the_zip_is_the_program_plus_the_marker_and_the_readme(portatil, tmp_path, capsys):
    dist = tmp_path / "dist"
    destino = tmp_path / "saida" / f"{portatil.NOME}.zip"
    destino.parent.mkdir()
    with zipfile.ZipFile(destino, "w") as anterior:
        anterior.writestr("da-rodada-anterior.txt", b"velho")
    do_programa = {p.relative_to(dist).as_posix(): p.read_bytes() for p in dist.rglob("*") if p.is_file()}
    assert portatil.main() == 0
    with zipfile.ZipFile(destino) as z:
        gravados = {nome: z.read(nome) for nome in z.namelist()}
    marcador = gravados.pop(f"{portatil.NOME}/portatil.txt")
    leiame = gravados.pop(f"{portatil.NOME}/LEIA-ME-PORTATIL.txt").decode("utf-8")
    assert gravados == {f"{portatil.NOME}/{nome}": dados for nome, dados in do_programa.items()}
    assert b"gravar os dados na propria pasta" in marcador
    assert leiame.startswith(f"PGN Tradutor Pro {portatil.__version__} ")
    # Em `dist/` o marcador iria para dentro do instalador.
    assert not (dist / "portatil.txt").exists()
    saida = capsys.readouterr().out
    assert f"gravado: {destino}\n{len(do_programa) + 2} arquivos, " in saida


def test_without_the_executable_it_says_how_to_build_it(portatil, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(portatil, "DIST", str(tmp_path / "nao-construido"))
    assert portatil.main() == 1
    assert "gerar-entregas.py --so-exe" in capsys.readouterr().out
    assert not (tmp_path / "saida").exists()


def test_a_marker_left_in_the_program_folder_blocks_the_zip(portatil, tmp_path, capsys):
    (tmp_path / "dist" / "portatil.txt").write_bytes(b"")
    assert portatil.main() == 1
    assert "tem o que nao e do programa: portatil.txt." in capsys.readouterr().out
    assert not (tmp_path / "saida").exists()


def test_a_tampered_offline_resource_blocks_the_zip(portatil, tmp_path, capsys):
    (tmp_path / "dist/_internal/languagetool/languagetool-server.jar").write_bytes(b"adulterado")
    assert portatil.main() == 1
    assert "ERRO: recursos offline incompletos ou alterados: " in capsys.readouterr().out
    assert not (tmp_path / "saida").exists()
