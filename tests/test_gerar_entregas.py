"""O roteiro das entregas do Windows, sem PyInstaller, Inno Setup nem rede.

Cada passo externo e trocado por um registro; o que se confere e a ordem dos
passos, o ambiente do build, onde o roteiro para e o que ele diz ao parar.
"""

import contextlib
import importlib.util
import io
import os
from pathlib import Path

import pytest

ROTEIRO = Path(__file__).resolve().parents[1] / "instalador" / "gerar-entregas.py"


@pytest.fixture
def roteiro(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("gerar_entregas_sob_teste", ROTEIRO)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.registro = []
    exe = tmp_path / "dist" / "programa.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    saida = tmp_path / "saida"
    saida.mkdir()
    monkeypatch.setattr(module, "EXE", str(exe))
    monkeypatch.setattr(module, "SAIDA", str(saida))
    monkeypatch.setattr(module.shutil, "which", lambda nome: "C:/uv/uv.exe")
    module.iscc_real = module._iscc
    monkeypatch.setattr(module, "_iscc", lambda: "C:/inno/ISCC.exe")
    monkeypatch.setattr(module, "build_provenance", lambda raiz, versao: module.registro.append("proveniencia") or {})
    monkeypatch.setattr(module, "validate_bundle",
                        lambda raiz, **k: module.registro.append(("bundle", Path(raiz).name, k)))
    monkeypatch.setattr(module, "validate_distribution",
                        lambda pasta, **k: module.registro.append(("dist", Path(pasta).name, k)))

    def rodar(passo, comando, env=None):
        module.registro.append(("rodar", passo, comando, env))
        prefixo = f"PGN-Tradutor-Pro-{module.__version__}"
        if passo == "portatil (zip)":
            (saida / (prefixo + "-portatil.zip")).write_bytes(b"zip")
        if passo == "instalador (Inno Setup)":
            (saida / (prefixo + "-instalador.exe")).write_bytes(b"setup")

    monkeypatch.setattr(module, "_rodar", rodar)
    monkeypatch.setattr(module, "export_runtime_sbom", lambda raiz, destino: Path(destino).write_text("{}"))
    monkeypatch.setattr(module, "write_provenance", lambda dados, destino: Path(destino).write_text("{}"))
    module.saida = saida
    return module


def _rodar(module, argv):
    texto = io.StringIO()
    with contextlib.redirect_stdout(texto):
        codigo = module.main(argv)
    return codigo, texto.getvalue()


def _passos(module):
    return [r[1] for r in module.registro if r[0] == "rodar"]


def test_unprepared_offline_resources_stop_before_any_build(roteiro, monkeypatch):
    def falha(raiz, **k):
        raise KeyError("packages")

    monkeypatch.setattr(roteiro, "validate_bundle", falha)
    codigo, texto = _rodar(roteiro, [])
    assert codigo == 1
    assert texto == ("ERRO: recursos offline indisponiveis: 'packages'\n"
                     "Prepare com: python ferramentas/preparar_languagetool.py fetch e runtime.\n")
    assert roteiro.registro == []


def test_without_uv_nothing_is_built(roteiro, monkeypatch):
    monkeypatch.setattr(roteiro.shutil, "which", lambda nome: None)
    codigo, texto = _rodar(roteiro, [])
    assert codigo == 1
    assert texto == "ERRO: `uv` nao esta no PATH (https://docs.astral.sh/uv/).\n"
    assert _passos(roteiro) == []


def test_the_executable_is_built_in_the_runtime_only_environment(roteiro, monkeypatch):
    monkeypatch.setenv("VIRTUAL_ENV", "C:/projeto/.venv")
    _rodar(roteiro, ["--so-exe", "--sem-google-experimental"])
    _, passo, comando, env = roteiro.registro[1]
    assert passo == "executavel (PyInstaller)"
    assert comando == ["C:/uv/uv.exe", "run", "--locked", "--no-dev", "--extra", "llm", "--with", "pyinstaller",
                       "python", "-m", "PyInstaller", "--noconfirm", "--clean", "PGN_Tradutor_Pro.spec"]
    assert env["UV_PROJECT_ENVIRONMENT"] == roteiro.AMBIENTE
    assert env["PGN_BUILD_DISABLE_EXPERIMENTAL_GOOGLE"] == "1"
    assert env["PGN_BUILD_USO_INTERNO"] == "0"
    assert "VIRTUAL_ENV" not in env
    assert os.environ["VIRTUAL_ENV"] == "C:/projeto/.venv"


def test_a_build_without_the_executable_fails_loudly(roteiro, tmp_path):
    Path(roteiro.EXE).unlink()
    with pytest.raises(SystemExit, match="FALHOU: o PyInstaller terminou sem gerar"):
        _rodar(roteiro, [])
    assert not any(r[0] == "dist" for r in roteiro.registro)


def test_only_the_executable_is_validated_and_reported(roteiro):
    codigo, texto = _rodar(roteiro, ["--so-exe"])
    assert codigo == 0
    assert roteiro.registro[0] == ("bundle", "vendor", {"allow_jdk": True, "release": True})
    assert roteiro.registro[-1] == ("dist", "dist", {"release": True})
    assert "proveniencia" not in roteiro.registro
    assert _passos(roteiro) == ["executavel (PyInstaller)"]
    assert texto == f"\nPronto: {os.path.dirname(roteiro.EXE)}\n"


def test_internal_use_skips_the_license_approval_and_warns(roteiro):
    codigo, texto = _rodar(roteiro, ["--uso-interno"])
    assert codigo == 0
    assert roteiro.registro[0] == ("bundle", "vendor", {"allow_jdk": True, "release": False})
    assert roteiro.registro[-1] == ("dist", "dist", {"release": False})
    assert roteiro.registro[1][3]["PGN_BUILD_USO_INTERNO"] == "1"
    assert _passos(roteiro) == ["executavel (PyInstaller)"]
    assert texto == (f"\nPronto: {os.path.dirname(roteiro.EXE)}\n"
                     "USO INTERNO: a redistribuicao do LanguageTool nao foi aprovada.\n"
                     "Nao distribua esta pasta; instalador e zip nao foram gerados.\n")


def test_without_inno_setup_only_the_executable_exists(roteiro, monkeypatch):
    monkeypatch.setattr(roteiro, "_iscc", lambda: None)
    codigo, texto = _rodar(roteiro, [])
    assert codigo == 1
    assert _passos(roteiro) == ["executavel (PyInstaller)"]
    assert texto == ("ERRO: Inno Setup 6 (ISCC.exe) nao encontrado. Instale-o, ou rode\n"
                     "com --so-exe para gerar so o executavel.\n")


def test_a_full_build_packages_then_lists_only_this_runs_files(roteiro, monkeypatch):
    antigo = roteiro.saida / "PGN-Tradutor-Pro-0.0.1-portatil.zip"
    antigo.write_bytes(b"velho")
    os.utime(antigo, (1_000, 1_000))
    monkeypatch.setattr(roteiro.time, "time", lambda: 2_000)
    codigo, texto = _rodar(roteiro, [])
    assert codigo == 0
    assert _passos(roteiro) == ["executavel (PyInstaller)", "portatil (zip)", "instalador (Inno Setup)"]
    assert roteiro.registro[1] == "proveniencia"
    _, _, zip_cmd, _ = roteiro.registro[4]
    _, _, inno_cmd, _ = roteiro.registro[5]
    assert zip_cmd[1:] == [os.path.join("instalador", "empacotar-portatil.py")]
    assert inno_cmd == ["C:/inno/ISCC.exe", "/Q", os.path.join("instalador", "PGN_Tradutor_Pro.iss")]
    prefixo = f"PGN-Tradutor-Pro-{roteiro.__version__}"
    listadas = texto.split("\nEntregas em instalador/saida/:\n")[1].splitlines()
    assert listadas == [f"  {nome}  (0.0 MB)" for nome in sorted(
        prefixo + sufixo for sufixo in ("-SHA256SUMS.txt", "-instalador.exe", "-portatil.zip",
                                        "-proveniencia.json", "-sbom-lock.json"))]


def _instalar_inno(pasta):
    pasta.mkdir(parents=True, exist_ok=True)
    iscc = pasta / "ISCC.exe"
    iscc.write_bytes(b"MZ")
    return str(iscc)


@pytest.fixture
def sem_inno(roteiro, tmp_path, monkeypatch):
    """As tres pastas de programas existem e o Inno Setup nao esta em nenhuma."""
    monkeypatch.setattr(roteiro.shutil, "which", lambda nome: None)
    pastas = {}
    for variavel in ("LOCALAPPDATA", "ProgramFiles(x86)", "ProgramFiles"):
        pastas[variavel] = tmp_path / variavel
        pastas[variavel].mkdir()
        monkeypatch.setenv(variavel, str(pastas[variavel]))
    return pastas


@pytest.mark.parametrize("variavel, sub", [
    ("LOCALAPPDATA", "Programs/Inno Setup 6"),
    ("ProgramFiles(x86)", "Inno Setup 6"),
    ("ProgramFiles", "Inno Setup 6"),
])
def test_inno_setup_is_found_where_each_install_mode_puts_it(roteiro, sem_inno, variavel, sub):
    assert roteiro.iscc_real() is None
    esperado = _instalar_inno(sem_inno[variavel] / sub)
    assert os.path.samefile(roteiro.iscc_real(), esperado)


def test_inno_setup_on_the_path_wins_and_missing_variables_are_skipped(roteiro, sem_inno, tmp_path, monkeypatch):
    instalado = _instalar_inno(sem_inno["ProgramFiles"] / "Inno Setup 6")
    monkeypatch.delenv("LOCALAPPDATA")
    monkeypatch.delenv("ProgramFiles(x86)")
    assert os.path.samefile(roteiro.iscc_real(), instalado)
    no_path = _instalar_inno(tmp_path / "no-path")
    monkeypatch.setattr(roteiro.shutil, "which", lambda nome: no_path if nome == "ISCC.exe" else None)
    assert roteiro.iscc_real() == no_path


def test_a_package_that_was_not_rewritten_is_not_delivered(roteiro, monkeypatch):
    prefixo = f"PGN-Tradutor-Pro-{roteiro.__version__}"
    for sufixo in ("-portatil.zip", "-instalador.exe"):
        (roteiro.saida / (prefixo + sufixo)).write_bytes(b"da rodada anterior")
    monkeypatch.setattr(roteiro, "_rodar", lambda passo, comando, env=None: None)
    with pytest.raises(SystemExit, match="não foi criada ou atualizada"):
        _rodar(roteiro, [])
    assert not (roteiro.saida / (prefixo + "-SHA256SUMS.txt")).exists()
