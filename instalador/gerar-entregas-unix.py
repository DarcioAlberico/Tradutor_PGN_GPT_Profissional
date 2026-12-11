# -*- coding: utf-8 -*-
"""Gera as entregas de macOS e Linux. O par do `gerar-entregas.py` (Windows).

    python instalador/gerar-entregas-unix.py

Roda na propria plataforma — o PyInstaller nao cruza sistemas — e por isso o
caminho normal e o workflow `entregas.yml`, num runner de macOS e outro de
Linux. Dois passos:

1. **O executavel**, pelo MESMO `PGN_Tradutor_Pro.spec` e do mesmo jeito que no
   Windows: ambiente so de execucao em `build/venv-exe`, montado do `uv.lock`
   com `--no-dev --extra llm`. Sem o LanguageTool embutido (o JDK fixado e o de
   Windows; ver o `.spec`).
2. **O pacote**:
   - macOS: `PGN-Tradutor-Pro-<versao>-macos-<arq>.dmg`, com o `.app` e o atalho
     para Aplicativos — arrastar um para o outro e a instalacao do Mac;
   - Linux: `PGN-Tradutor-Pro-<versao>-linux-<arq>.deb` (Debian, Ubuntu, Mint:
     instala em `/opt`, poe `pgn-tradutor-pro` no PATH e o atalho no menu) e um
     `.tar.gz` com `instalar.sh` para as outras distribuicoes, que instala na
     pasta pessoal sem `sudo`.

Tudo sai em `instalador/saida/`, com `SHA256SUMS`. Os dados do usuario nunca
vao no pacote: o programa os guarda em `~/Library/Application Support` (Mac) ou
`~/.local/share` (Linux), ver `tradutor_pgn/app_paths.py`.
"""
import io
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import textwrap

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
from tradutor_pgn import __version__  # noqa: E402
from tradutor_pgn.delivery_hashes import write_checksums  # noqa: E402

AMBIENTE = os.path.join(RAIZ, "build", "venv-exe")
SAIDA = os.path.join(RAIZ, "instalador", "saida")
DIST = os.path.join(RAIZ, "dist")
NOME = "PGN_Tradutor_Pro"
PACOTE = "pgn-tradutor-pro"
TITULO = "PGN Tradutor Pro"
ICONE_ICO = os.path.join(RAIZ, "recursos", "PGN_Tradutor_Pro.ico")


def _rodar(passo, comando, env=None, cwd=RAIZ):
    print(f"\n=== {passo} ===\n> {' '.join(comando)}", flush=True)
    resultado = subprocess.run(comando, cwd=cwd, env=env)
    if resultado.returncode != 0:
        raise SystemExit(f"\nFALHOU em: {passo} (codigo {resultado.returncode})")


def arquitetura():
    maquina = platform.machine().lower()
    return {"x86_64": "x86_64", "amd64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}.get(maquina, maquina)


def construir_executavel(uv):
    env = dict(os.environ, UV_PROJECT_ENVIRONMENT=AMBIENTE)
    env.setdefault("PGN_BUILD_DISABLE_EXPERIMENTAL_GOOGLE", "0")
    env["PGN_BUILD_USO_INTERNO"] = "0"
    env.pop("VIRTUAL_ENV", None)
    extras = ["--with", "pyinstaller"]
    if sys.platform == "darwin":
        extras += ["--with", "pillow"]   # converte o .ico no .icns do .app
    _rodar(
        "executavel (PyInstaller)",
        [uv, "run", "--locked", "--no-dev", "--extra", "llm", *extras,
         "python", "-m", "PyInstaller", "--noconfirm", "--clean", "PGN_Tradutor_Pro.spec"],
        env=env,
    )


def icone_png(destino, lado=256):
    """O icone do programa como PNG, para o menu do Linux.

    O `recursos/PGN_Tradutor_Pro.png` ja existe; o `.ico` convertido (Pillow so
    no build) e o plano B para um checkout sem ele.
    """
    pronto = os.path.join(RAIZ, "recursos", "PGN_Tradutor_Pro.png")
    if os.path.isfile(pronto):
        shutil.copyfile(pronto, destino)
        return
    codigo = textwrap.dedent(f"""
        from PIL import Image
        im = Image.open({ICONE_ICO!r})
        tamanhos = sorted(im.info.get("sizes", [im.size]))
        im.size = max(tamanhos)
        im.load()
        im.convert("RGBA").resize(({lado}, {lado})).save({destino!r})
    """)
    _rodar("icone PNG", [shutil.which("uv"), "run", "--no-project", "--with", "pillow", "python", "-c", codigo])


def empacotar_mac(arq):
    app = os.path.join(DIST, f"{TITULO}.app")
    if not os.path.isdir(app):
        raise SystemExit(f"FALHOU: o PyInstaller terminou sem gerar {app}")
    palco = os.path.join(RAIZ, "build", "dmg")
    shutil.rmtree(palco, ignore_errors=True)
    os.makedirs(palco)
    # `ditto` preserva atributos e links simbolicos do .app; `copytree` nao.
    _rodar("copiar o .app", ["ditto", app, os.path.join(palco, f"{TITULO}.app")])
    os.symlink("/Applications", os.path.join(palco, "Applications"))
    dmg = os.path.join(SAIDA, f"PGN-Tradutor-Pro-{__version__}-macos-{arq}.dmg")
    if os.path.exists(dmg):
        os.remove(dmg)
    _rodar("imagem de disco (.dmg)", ["hdiutil", "create", "-volname", TITULO, "-srcfolder", palco,
                                      "-ov", "-format", "UDZO", dmg])
    return [dmg]


DESKTOP = """[Desktop Entry]
Type=Application
Name=PGN Tradutor Pro
Comment=Traduz os comentarios de arquivos PGN de xadrez
Exec={exec}
Icon={icon}
Terminal=false
Categories=Office;Education;
StartupWMClass=PGN_Tradutor_Pro
"""


def empacotar_linux(arq):
    pasta = os.path.join(DIST, NOME)
    if not os.path.isfile(os.path.join(pasta, NOME)):
        raise SystemExit(f"FALHOU: o PyInstaller terminou sem gerar {pasta}/{NOME}")
    png = os.path.join(RAIZ, "build", f"{PACOTE}.png")
    icone_png(png)
    entregas = []

    # .deb ----------------------------------------------------------------
    deb_arq = {"x86_64": "amd64", "arm64": "arm64"}.get(arq, arq)
    raiz_deb = os.path.join(RAIZ, "build", "deb")
    shutil.rmtree(raiz_deb, ignore_errors=True)
    shutil.copytree(pasta, os.path.join(raiz_deb, "opt", PACOTE), symlinks=True)
    os.makedirs(os.path.join(raiz_deb, "usr", "bin"))
    os.symlink(f"/opt/{PACOTE}/{NOME}", os.path.join(raiz_deb, "usr", "bin", PACOTE))
    apps = os.path.join(raiz_deb, "usr", "share", "applications")
    icones = os.path.join(raiz_deb, "usr", "share", "icons", "hicolor", "256x256", "apps")
    os.makedirs(apps)
    os.makedirs(icones)
    shutil.copyfile(png, os.path.join(icones, f"{PACOTE}.png"))
    with open(os.path.join(apps, f"{PACOTE}.desktop"), "w", encoding="utf-8") as f:
        f.write(DESKTOP.format(exec=f"/opt/{PACOTE}/{NOME}", icon=PACOTE))
    tamanho_kb = sum(os.path.getsize(os.path.join(r, n)) for r, _d, ns in os.walk(raiz_deb)
                     for n in ns if not os.path.islink(os.path.join(r, n))) // 1024
    os.makedirs(os.path.join(raiz_deb, "DEBIAN"))
    with open(os.path.join(raiz_deb, "DEBIAN", "control"), "w", encoding="utf-8") as f:
        f.write(textwrap.dedent(f"""\
            Package: {PACOTE}
            Version: {__version__}
            Section: misc
            Priority: optional
            Architecture: {deb_arq}
            Installed-Size: {tamanho_kb}
            Maintainer: DarcioAlberico <https://github.com/DarcioAlberico/Tradutor_PGN_GPT_Profissional>
            Homepage: https://github.com/DarcioAlberico/Tradutor_PGN_GPT_Profissional
            Description: Tradutor de comentarios de partidas de xadrez (PGN)
             Traduz os comentarios de arquivos PGN com glossario, revisao e
             motores de traducao (Google, LibreTranslate, Claude, ChatGPT,
             DeepSeek ou um modelo local pela linha de comando).
            """))
    deb = os.path.join(SAIDA, f"PGN-Tradutor-Pro-{__version__}-linux-{arq}.deb")
    _rodar(".deb", ["dpkg-deb", "--root-owner-group", "--build", raiz_deb, deb])
    entregas.append(deb)

    # .tar.gz com instalar.sh ---------------------------------------------
    nome_tar = f"PGN-Tradutor-Pro-{__version__}-linux-{arq}"
    tgz = os.path.join(SAIDA, nome_tar + ".tar.gz")
    # Dedent ANTES de inserir o .desktop: as linhas dele nao tem o recuo do
    # modelo, e o dedent depois nao acharia recuo comum para tirar.
    instalar = textwrap.dedent("""\
        #!/bin/sh
        # Instala o PGN Tradutor Pro na pasta pessoal, sem sudo.
        # Desinstalar: ./instalar.sh --remover
        set -e
        DESTINO="${XDG_DATA_HOME:-$HOME/.local/share}/@PACOTE@"
        APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
        BIN="$HOME/.local/bin"
        if [ "$1" = "--remover" ]; then
            rm -rf "$DESTINO" "$APPS/@PACOTE@.desktop" "$BIN/@PACOTE@"
            echo "Removido. Os seus dados (glossario, banco) ficam em ~/.local/share/PGN Tradutor Pro."
            exit 0
        fi
        AQUI="$(cd "$(dirname "$0")" && pwd)"
        rm -rf "$DESTINO"
        mkdir -p "$DESTINO" "$APPS" "$BIN"
        cp -a "$AQUI/@NOME@/." "$DESTINO/"
        cp "$AQUI/@PACOTE@.png" "$DESTINO/@PACOTE@.png"
        ln -sf "$DESTINO/@NOME@" "$BIN/@PACOTE@"
        cat > "$APPS/@PACOTE@.desktop" <<FIM
        @DESKTOP@
        FIM
        echo "Instalado em $DESTINO. Abra pelo menu ou com: @PACOTE@"
        """)
    desktop = DESKTOP.format(exec="$DESTINO/" + NOME, icon="$DESTINO/" + PACOTE + ".png").strip()
    instalar = (instalar.replace("@DESKTOP@", desktop)
                .replace("@PACOTE@", PACOTE).replace("@NOME@", NOME))
    with tarfile.open(tgz, "w:gz") as tar:
        tar.add(pasta, arcname=f"{nome_tar}/{NOME}")
        tar.add(png, arcname=f"{nome_tar}/{PACOTE}.png")
        dado = instalar.encode("utf-8")
        info = tarfile.TarInfo(f"{nome_tar}/instalar.sh")
        info.size, info.mode = len(dado), 0o755
        tar.addfile(info, io.BytesIO(dado))
    entregas.append(tgz)
    return entregas


def main(argv):
    if sys.platform not in ("darwin", "linux"):
        print("Este roteiro e para macOS e Linux; no Windows use instalador/gerar-entregas.py.")
        return 1
    uv = shutil.which("uv")
    if not uv:
        print("ERRO: `uv` nao esta no PATH (https://docs.astral.sh/uv/).")
        return 1
    os.makedirs(SAIDA, exist_ok=True)
    arq = arquitetura()
    construir_executavel(uv)
    entregas = empacotar_mac(arq) if sys.platform == "darwin" else empacotar_linux(arq)
    sistema = "macos" if sys.platform == "darwin" else "linux"
    somas = os.path.join(SAIDA, f"PGN-Tradutor-Pro-{__version__}-{sistema}-{arq}-SHA256SUMS.txt")
    write_checksums(entregas, somas)
    print("\nEntregas em instalador/saida/:")
    for caminho in [*entregas, somas]:
        print(f"  {os.path.basename(caminho)}  ({os.path.getsize(caminho) / 1024 / 1024:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
