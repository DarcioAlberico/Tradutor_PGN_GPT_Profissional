# -*- coding: utf-8 -*-
"""Gera as entregas do Windows num comando so.

    python instalador/gerar-entregas.py            # executavel, instalador e portatil
    python instalador/gerar-entregas.py --so-exe   # so o dist/ do PyInstaller
    python instalador/gerar-entregas.py --uso-interno  # dist/ com o LanguageTool sem aprovacao de licencas; nao distribuir
    python instalador/gerar-entregas.py --sem-google-experimental  # desabilita ambos os motores não oficiais

Tres passos, nesta ordem, parando no primeiro que falhar:

1. **O executavel**, pelo PyInstaller, num ambiente SO de execucao em
   `build/venv-exe`, montado do `uv.lock` com `--no-dev --extra llm`. O
   ambiente separado e a razao deste roteiro existir: o PyInstaller leva tudo o
   que o interpretador tiver e a analise alcancar. Construido do `.venv` de
   desenvolvimento o pacote levava o mypy e o pygments (86 MB contra 80 MB);
   construido de um Python global, qualquer coisa; e sem `--extra llm` saia sem
   o motor Claude, em silencio. A variavel `UV_PROJECT_ENVIRONMENT` vale so para
   o processo filho — no PowerShell, defini-la na sessao faria o `uv run` dos
   testes cair depois nesse ambiente sem pytest.
2. **O zip portatil**, pelo `instalador/empacotar-portatil.py` — que antes
   confere que a pasta do programa so tem o `.exe` e o `_internal`: nenhuma
   chave de API, banco ou glossario de quem construiu vai junto (I11).
3. **O instalador**, pelo Inno Setup (`instalador/PGN_Tradutor_Pro.iss`).

Tudo sai em `instalador/saida/`. So usa a biblioteca padrao: roda com qualquer
Python 3, e o `uv` tem de estar no PATH.
"""
import os
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import time

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
from tradutor_pgn import __version__  # noqa: E402
from tradutor_pgn.delivery_hashes import (  # noqa: E402
    build_provenance, export_runtime_sbom, write_checksums, write_provenance,
)
from ferramentas.preparar_languagetool import validate_bundle, validate_distribution  # noqa: E402

AMBIENTE = os.path.join(RAIZ, "build", "venv-exe")
SAIDA = os.path.join(RAIZ, "instalador", "saida")
EXE = os.path.join(RAIZ, "dist", "PGN_Tradutor_Pro", "PGN_Tradutor_Pro.exe")


def _iscc():
    """O compilador do Inno Setup, onde ele costuma estar.

    Instalado "so para mim", o Inno Setup 6 fica em `%LOCALAPPDATA%\\Programs` —
    e o caso desta maquina de desenvolvimento, e procurar so no PATH e em
    `Program Files` dizia que ele nao existia.
    """
    candidatos = [shutil.which("ISCC.exe") or ""]
    for base in ("LOCALAPPDATA", "ProgramFiles(x86)", "ProgramFiles"):
        pasta = os.environ.get(base)
        if pasta:
            sub = ("Programs", "Inno Setup 6") if base == "LOCALAPPDATA" else ("Inno Setup 6",)
            candidatos.append(os.path.join(pasta, *sub, "ISCC.exe"))
    return next((c for c in candidatos if c and os.path.isfile(c)), None)


def _rodar(passo, comando, env=None):
    print(f"\n=== {passo} ===\n> {' '.join(comando)}", flush=True)
    resultado = subprocess.run(comando, cwd=RAIZ, env=env)
    if resultado.returncode != 0:
        raise SystemExit(f"\nFALHOU em: {passo} (codigo {resultado.returncode})")


def _assinatura(caminho):
    try:
        info = os.stat(caminho)
    except FileNotFoundError:
        return None
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino


def _recursos_offline_prontos(interno):
    try:
        validate_bundle(Path(RAIZ) / "build/vendor", allow_jdk=True, release=not interno)
    except (OSError, ValueError, KeyError) as exc:
        print(f"ERRO: recursos offline indisponiveis: {exc}")
        print("Prepare com: python ferramentas/preparar_languagetool.py fetch e runtime.")
        return False
    return True


def _ambiente_do_build(argv, interno):
    env = dict(os.environ, UV_PROJECT_ENVIRONMENT=AMBIENTE)
    env["PGN_BUILD_DISABLE_EXPERIMENTAL_GOOGLE"] = "1" if "--sem-google-experimental" in argv else "0"
    env["PGN_BUILD_USO_INTERNO"] = "1" if interno else "0"
    # Um `.venv` ativado deixa o VIRTUAL_ENV apontando para ele, e o uv avisa
    # que vai ignora-lo. Tirar a variavel so tira o aviso.
    env.pop("VIRTUAL_ENV", None)
    return env


def _avisar_so_exe(interno):
    print(f"\nPronto: {os.path.dirname(EXE)}")
    if interno:
        print("USO INTERNO: a redistribuicao do LanguageTool nao foi aprovada.")
        print("Nao distribua esta pasta; instalador e zip nao foram gerados.")


def _empacotar(iscc, entregas):
    """O zip e o instalador; cada entrega tem de ter sido gravada por ESTA rodada."""
    anteriores = [_assinatura(caminho) for caminho in entregas]
    _rodar("portatil (zip)", [sys.executable, os.path.join("instalador", "empacotar-portatil.py")])
    _rodar("instalador (Inno Setup)", [iscc, "/Q", os.path.join("instalador", "PGN_Tradutor_Pro.iss")])
    if any((atual := _assinatura(caminho)) is None or atual == anterior
           for caminho, anterior in zip(entregas, anteriores)):
        raise SystemExit("FALHOU: uma entrega não foi criada ou atualizada nesta execução")


def _gravar_metadados(prefixo, entregas, provenance):
    sbom = os.path.join(SAIDA, prefixo + "-sbom-lock.json")
    export_runtime_sbom(RAIZ, sbom)
    with open(sbom, "rb") as stream:
        provenance["sbom_sha256"] = hashlib.sha256(stream.read()).hexdigest()
    checksums = os.path.join(SAIDA, prefixo + "-SHA256SUMS.txt")
    write_checksums([*entregas, sbom], checksums)
    with open(checksums, "rb") as stream:
        provenance["checksums_sha256"] = hashlib.sha256(stream.read()).hexdigest()
    write_provenance(provenance, os.path.join(SAIDA, prefixo + "-proveniencia.json"))


def _listar_entregas(inicio):
    # So o que ESTA rodada gravou: a pasta guarda as entregas de versoes
    # anteriores, e lista-las junto misturaria o novo com o velho.
    print("\nEntregas em instalador/saida/:")
    for nome in sorted(os.listdir(SAIDA)):
        caminho = os.path.join(SAIDA, nome)
        if os.path.getmtime(caminho) >= inicio:
            print(f"  {nome}  ({os.path.getsize(caminho) / 1024 / 1024:.1f} MB)")


def main(argv):
    inicio = time.time()
    # Build de USO INTERNO: o executavel com o LanguageTool para testar nesta
    # maquina enquanto a redistribuicao dele nao foi aprovada
    # (`recursos/languagetool-release-approval.json`). So a aprovacao de
    # licencas deixa de ser exigida — hashes, inventario e a lista do que pode
    # ir na pasta continuam conferidos — e por isso ele nunca vira instalador
    # nem zip: o que nao pode ser redistribuido nao sai empacotado para isso.
    interno = "--uso-interno" in argv
    if interno:
        argv = [*argv, "--so-exe"]
    if not _recursos_offline_prontos(interno):
        return 1
    uv = shutil.which("uv")
    if not uv:
        print("ERRO: `uv` nao esta no PATH (https://docs.astral.sh/uv/).")
        return 1

    provenance = build_provenance(RAIZ, __version__) if "--so-exe" not in argv else None
    _rodar(
        "executavel (PyInstaller)",
        [uv, "run", "--locked", "--no-dev", "--extra", "llm", "--with", "pyinstaller",
         "python", "-m", "PyInstaller", "--noconfirm", "--clean", "PGN_Tradutor_Pro.spec"],
        env=_ambiente_do_build(argv, interno),
    )
    if not os.path.isfile(EXE):
        raise SystemExit(f"\nFALHOU: o PyInstaller terminou sem gerar {EXE}")
    validate_distribution(Path(EXE).parent, release=not interno)
    if "--so-exe" in argv:
        _avisar_so_exe(interno)
        return 0

    iscc = _iscc()
    if not iscc:
        print("ERRO: Inno Setup 6 (ISCC.exe) nao encontrado. Instale-o, ou rode")
        print("com --so-exe para gerar so o executavel.")
        return 1
    # O zip vem ANTES do instalador porque e o `empacotar-portatil.py` que
    # confere a pasta do programa (so o `.exe` e o `_internal`, garantia I11):
    # se ela tiver uma chave de API, um banco ou um marcador, nenhuma das duas
    # entregas sai.
    prefixo = f"PGN-Tradutor-Pro-{__version__}"
    entregas = [os.path.join(SAIDA, prefixo + "-instalador.exe"),
                os.path.join(SAIDA, prefixo + "-portatil.zip")]
    _empacotar(iscc, entregas)
    _gravar_metadados(prefixo, entregas, provenance)
    _listar_entregas(inicio)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main(sys.argv[1:]))
