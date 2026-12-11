# -*- mode: python ; coding: utf-8 -*-
"""Receita do executavel para Windows.

    python instalador/gerar-entregas.py

O roteiro roda o PyInstaller num ambiente SO de execucao (`build/venv-exe`,
montado do `uv.lock` com `--no-dev --extra llm`), e nao no interpretador de
quem chama: o build leva tudo o que o interpretador tiver e a analise alcancar,
e o `.venv` de desenvolvimento tem o mypy e o pytest (ver `excludes`), enquanto
um Python global pode ter qualquer coisa.

Sai em `dist/PGN_Tradutor_Pro/`, e a pasta esta COMPLETA — nada precisa ser
copiado para dentro dela depois (ROADMAP 21). Ate a versao anterior era preciso
copiar o `Substituicoes.txt` a mao, e essa instrucao era uma armadilha: um
instalador que a seguisse sobrescreveria o glossario curado do usuario na
primeira atualizacao.

**Dados de usuario nao ficam mais ao lado do `.exe`.** O programa empacotado os
guarda em `%APPDATA%\\PGN Tradutor Pro\\` (ver `tradutor_pgn/app_paths.py`), o
que e o que permite substituir a pasta do programa inteira numa atualizacao sem
tocar em nada que seja dele.

O que vai DENTRO do pacote continua sendo dado de programa: o `spelling.ssp`, o
dicionario-semente, o `Termos-suspeitos.txt` — e agora o glossario INICIAL, uma
copia do `Substituicoes.txt` do projeto que a primeira execucao instala na pasta
de dados quando ainda nao ha nenhum la.
"""

import os
import json
from pathlib import Path
import re
import runpy
import shutil
import sys

# Falha antes da analise se faltar recurso, checksum ou auditoria de licencas.
# O JDK de build fica fora; somente a lista validada vai para _internal/.
# `PGN_BUILD_USO_INTERNO=1` vem so do `gerar-entregas.py --uso-interno`, que
# nunca empacota instalador nem zip: e o unico caso em que a aprovacao de
# licencas do LanguageTool deixa de ser exigida.
#
# Mac e Linux saem SEM o LanguageTool: o JDK fixado em
# `recursos/languagetool-lock.json` e o de Windows x64, e o assistente de
# escrita diz na janela que o verificador nao esta disponivel. O resto do
# programa — traducao, glossario, editor, IA local — e o mesmo.
WINDOWS = sys.platform == "win32"
MAC = sys.platform == "darwin"
if WINDOWS:
    OFFLINE_DATAS = runpy.run_path("ferramentas/preparar_languagetool.py")["bundle_datas"](
        Path("build/vendor").resolve(),
        release=os.environ.get("PGN_BUILD_USO_INTERNO") != "1",
    )
else:
    OFFLINE_DATAS = []
    print(f"AVISO: build para {sys.platform}: sem o LanguageTool embutido (so ha JDK de Windows).")

# A versao sai do codigo, e nao daqui. Lida por regex e nao por `import` porque o
# `.spec` roda no interpretador do PyInstaller, com o diretorio do projeto fora
# do `sys.path`: importar `tradutor_pgn` aqui funciona por acidente da pasta
# atual, e um dia deixaria de funcionar sem aviso.
VERSAO = re.search(
    r'^__version__ = "([^"]+)"',
    open(os.path.join("tradutor_pgn", "__init__.py"), encoding="utf-8").read(),
    re.MULTILINE,
).group(1)

# O recurso de versao do Windows: e ele que aparece nas propriedades do arquivo,
# e e dele que o instalador le a versao em vez de declarar a sua (ROADMAP 21.6).
# Quatro numeros porque o formato exige quatro; o quarto e sempre zero.
FILEVERS = tuple(int(p) for p in VERSAO.split(".")) + (0,)
VERSION_INFO = os.path.join("build", "version_info.txt")
os.makedirs("build", exist_ok=True)
with open(VERSION_INFO, "w", encoding="utf-8") as f:
    f.write(f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={FILEVERS}, prodvers={FILEVERS},
    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)
  ),
  kids=[
    StringFileInfo([StringTable('041604B0', [
      StringStruct('CompanyName', 'DarcioAlberico'),
      StringStruct('FileDescription', 'PGN Tradutor Pro'),
      StringStruct('FileVersion', '{VERSAO}'),
      StringStruct('InternalName', 'PGN_Tradutor_Pro'),
      StringStruct('OriginalFilename', 'PGN_Tradutor_Pro.exe'),
      StringStruct('ProductName', 'PGN Tradutor Pro'),
      StringStruct('ProductVersion', '{VERSAO}')])]),
    VarFileInfo([VarStruct('Translation', [1046, 1200])])
  ]
)
""")
print(f"Versao embutida no executavel: {VERSAO}")

from PyInstaller.utils.hooks import collect_all

# O customtkinter carrega temas (`.json`) e assets em tempo de execucao, entao
# nao basta trazer o modulo: sem os dados a janela abre sem estilo, ou nem abre.
datas, binaries, hiddenimports = collect_all("customtkinter")
datas += OFFLINE_DATAS

# Política é fixada no build, não lida da variável de ambiente em execução.
_disable_google = os.environ.get("PGN_BUILD_DISABLE_EXPERIMENTAL_GOOGLE", "0")
if _disable_google not in ("0", "1"):
    raise ValueError("PGN_BUILD_DISABLE_EXPERIMENTAL_GOOGLE deve ser 0 ou 1")
os.makedirs("build", exist_ok=True)
_policy_file = os.path.join("build", "_build_policy.json")
with open(_policy_file, "w", encoding="utf-8") as policy_file:
    json.dump({"version": 1, "experimental_google": _disable_google == "0"}, policy_file)
datas.append((_policy_file, "tradutor_pgn"))
print("Google experimental " + ("desabilitado" if _disable_google == "1" else "habilitado") + " neste build")

# O dicionario do "Normalizar PGN" (~29 MB), embutido para o botao funcionar sem
# preparo nenhum na maquina de destino.
#
# **Este vai para dentro do pacote, e o `Substituicoes.txt` nao** — a diferenca
# nao e de tamanho, e de como cada um e localizado. O glossario sai de
# `sys.argv[0]`, que aponta para o lado do `.exe`; o `spelling.ssp` sai de
# `__file__` (ver `DEFAULT_SPELLING_PATH`), que sob PyInstaller aponta para
# dentro do `_internal`. Cada arquivo vai aonde o programa de fato o procura, e
# isso foi verificado com uma sonda, e nao deduzido.
#
# Ficar em `_internal\spelling_ssp\` nao o torna intocavel: o build e onedir,
# entao o arquivo esta em disco e da para troca-lo por uma versao mais nova das
# classificacoes sem reconstruir nada.
# O dicionario-semente segue a MESMA regra do `spelling.ssp`, e pelo mesmo
# motivo: ele vem com o programa, e localizado por `__file__` (ver
# `_default_seed_path`), e por isso vai para dentro do pacote — ao lado do
# modulo, em `_internal\tradutor_pgn\`. O `Substituicoes.txt` do usuario
# continua fora, ao lado do `.exe`, onde ele pode edita-lo. Sao dois arquivos
# de glossario com donos diferentes, e mantê-los em pastas diferentes e o que
# impede a atualizacao do programa de tocar o trabalho de quem usa.
# O glossario INICIAL: uma copia do `Substituicoes.txt` do projeto, embutida com
# outro nome. O nome diferente nao e capricho — dentro do pacote ele e dado de
# programa, e um arquivo chamado `Substituicoes.txt` la dentro seria confundido
# com o do usuario justamente por quem estivesse procurando onde o dele foi
# parar. A primeira execucao o copia para a pasta de dados, e so quando nao ha
# glossario nenhum (ver `tradutor_pgn/first_run.py`).
#
# A copia sai para `build/`, e nao para dentro de `tradutor_pgn/`: gerar arquivo
# na arvore de fontes durante o build suja o `git status` e, mais cedo ou mais
# tarde, alguem commita a copia.
GLOSSARIO = "Substituicoes.txt"
if os.path.exists(GLOSSARIO):
    os.makedirs("build", exist_ok=True)
    INICIAL = os.path.join("build", "Substituicoes-inicial.txt")
    shutil.copyfile(GLOSSARIO, INICIAL)
    datas += [(INICIAL, "tradutor_pgn")]
else:
    print(
        "AVISO: Substituicoes.txt nao encontrado; o executavel sai sem glossario "
        "inicial e a primeira execucao abre sem regras (garantia S5)."
    )

# TODO `.txt` que mora ao lado do modulo, por varredura e nao por lista.
#
# A lista escrita a mao falhou: o `Termos-suspeitos.txt` entrou no programa na
# secao 16 e ninguem lembrou de acrescenta-lo aqui. No empacotado ele
# simplesmente nao existia, e `load_suspect_terms` devolve vazio **em silencio**
# quando o arquivo falta — o executavel perdia a heuristica de terminologia da
# garantia Q1 sem uma linha de aviso, e so um build examinado arquivo a arquivo
# mostraria isso.
#
# A varredura tem a propriedade que a lista nao tinha: acrescentar um dado de
# programa ao pacote passa a ser copiar o arquivo para `tradutor_pgn/`, e nao
# lembrar de dois lugares.
DADOS_DO_MODULO = sorted(
    os.path.join("tradutor_pgn", nome)
    for nome in os.listdir("tradutor_pgn")
    if nome.lower().endswith(".txt")
)
if DADOS_DO_MODULO:
    datas += [(caminho, "tradutor_pgn") for caminho in DADOS_DO_MODULO]
    print("Dados do modulo embutidos: " + ", ".join(
        os.path.basename(c) for c in DADOS_DO_MODULO
    ))
else:
    print(
        "AVISO: nenhum .txt em tradutor_pgn/; o executavel sai sem a terminologia "
        "embutida e sem a lista de termos suspeitos."
    )

# Os dicionarios de prosa (ROADMAP 26), por VARREDURA e nao por lista — a mesma
# licao do `Termos-suspeitos.txt` logo acima: acrescentar um idioma passa a ser
# copiar o par `.dic`/`.aff` para `dicionarios/`, e nao lembrar de dois lugares.
DICIONARIOS = "dicionarios"
if os.path.isdir(DICIONARIOS):
    # `.txt` e `.md` entram junto com os dicionarios, e o motivo nao e
    # arrumacao: o `pt_BR` e LGPL 2.1, e a licenca exige que o texto dela
    # acompanhe a redistribuicao. Empacotar por extensao, e nao por nome, e o
    # que impede a licenca de ficar para tras quando outro idioma entrar.
    ARQUIVOS_DIC = sorted(
        os.path.join(DICIONARIOS, nome)
        for nome in os.listdir(DICIONARIOS)
        if nome.lower().endswith((".dic", ".aff", ".txt", ".md"))
    )
    PARES = [c for c in ARQUIVOS_DIC if c.lower().endswith((".dic", ".aff"))]
    if PARES:
        datas += [(caminho, DICIONARIOS) for caminho in ARQUIVOS_DIC]
        print("Dicionarios de prosa embutidos: " + ", ".join(
            os.path.basename(c) for c in ARQUIVOS_DIC
        ))
    else:
        print(
            f"AVISO: {DICIONARIOS}/ existe mas esta sem par .dic/.aff. O "
            "executavel sai sem corretor de prosa, e a janela de edicao vai "
            "dizer que nao ha dicionario para o idioma."
        )
else:
    print(
        f"AVISO: {DICIONARIOS}/ nao encontrado. O executavel sai sem corretor "
        "de prosa (a janela avisa; nada mais deixa de funcionar)."
    )

# O icone. Vai em DOIS lugares, e os dois sao necessarios: como recurso do
# `.exe` (`icon=` la embaixo), que e o que o Explorer e a barra de tarefas
# mostram, e como arquivo dentro do pacote, que e de onde `apply_window_icon` o
# le para por na janela. Um so nao serve — o recurso do `.exe` nao e um caminho
# que o Tk consiga abrir (ROADMAP 27).
ICONE = os.path.join("recursos", "PGN_Tradutor_Pro.ico")
if os.path.exists(ICONE):
    datas += [(ICONE, "recursos")]
    if MAC:
        # O `.app` quer `.icns`; o PyInstaller converte o `.ico` sozinho quando
        # tem o Pillow, e sem ele falharia. Sem Pillow, o icone padrao.
        try:
            import PIL  # noqa: F401
        except ImportError:
            ICONE = None
else:
    ICONE = None
    print(
        "AVISO: recursos/PGN_Tradutor_Pro.ico nao encontrado. O executavel sai "
        "com o icone padrao do PyInstaller e a janela com o do Tk. "
        "`python recursos/gerar_icone.py` o refaz."
    )

SPELLING = os.path.join("spelling_ssp", "spelling.ssp")
if os.path.exists(SPELLING):
    datas += [(SPELLING, "spelling_ssp")]
else:
    # Nao aborta: o resto do programa nao depende do dicionario, e quem quiser
    # empacotar sem ele (ou tiver apagado os 30 MB da pasta) continua conseguindo
    # gerar o executavel. O aviso existe para que a ausencia seja uma decisao
    # vista, e nao um botao que falha na maquina do usuario final.
    #
    # A versao anterior deste comentario dizia que o `spelling.ssp` nao e
    # versionado, e ele **e** — esta no repositorio desde o commit que o
    # acrescentou, e um clone limpo o tem.
    print(
        f"AVISO: {SPELLING} nao encontrado. O executavel sai sem o dicionario, "
        'e o botao "Normalizar PGN" vai falhar dizendo que o arquivo nao existe.'
    )

# O unico import condicional do programa (`try: import chardet`, em pgn_utils).
# A analise estatica o encontra; fica declarado porque o modo de falha e
# silencioso — sem `chardet` a deteccao de codificacao cai para os ramos de
# fallback e continua correta (garantia E4), so que pior.
hiddenimports += ["chardet"]

# O motor do corretor de prosa (ROADMAP 26) e o SEGUNDO import condicional
# (`try: from spylls.hunspell import Dictionary`, em prose_spellcheck). A
# analise estatica tambem o encontra — o build de 2026-08-03 levou 38 modulos
# dele sem ninguem pedir —, mas so se o interpretador que roda o PyInstaller o
# tiver: um build a partir de um ambiente sem `spylls` saia sem corretor, em
# silencio, com os dicionarios embutidos e ninguem para le-los (ROADMAP 28.1).
# Declarar e avisar e o que transforma esse silencio num aviso; os `.dic` de
# exemplo que o pacote traz (en, ru, sv) ficam de fora — o corretor usa os de
# `dicionarios/`.
try:
    import spylls.hunspell  # noqa: F401
except ImportError:
    print(
        "AVISO: `spylls` nao esta instalado neste interpretador. O executavel "
        "sai SEM o corretor de prosa, mesmo com os dicionarios embutidos. "
        "Instale-o (`uv sync`) e reconstrua."
    )
else:
    hiddenimports += ["spylls.hunspell"]

# O SDK do Claude (ROADMAP 28.7) e o TERCEIRO import condicional (`import
# anthropic` dentro das funcoes de `llm_providers`), e o unico que e extra
# OPCIONAL do projeto: `uv sync` sem `--extra llm` nao o instala. O build do CI
# saia assim, e no `.exe` escolher o Claude dava "O pacote 'anthropic' nao esta
# instalado... Instale com: uv sync --extra llm" — um conselho que quem so tem
# o executavel nao tem como seguir. ChatGPT e DeepSeek falam por `requests` e
# nao dependem dele. A analise estatica o encontra quando ele esta instalado;
# o que falta e o aviso quando nao esta.
try:
    import anthropic  # noqa: F401
except ImportError:
    print(
        "AVISO: `anthropic` nao esta instalado neste interpretador. O executavel "
        "sai SEM o motor Claude (ChatGPT e DeepSeek continuam). Construa com "
        "`--extra llm` (ver o README, secao Executavel)."
    )

# Excluidos por medicao, e nao por palpite: nenhum dos dois e carregado ao
# importar o programa, e juntos custavam 36 dos 85 MB do primeiro build. Eles
# entram como dependencias **opcionais** de quem o programa usa de verdade —
# numpy pelo PIL, cryptography pelo urllib3 — e as duas funcionam sem eles. O
# PIL tambem nao vem mais: o customtkinter o importa num `try`, so para o
# `CTkImage`, que o programa nao usa, e o ambiente so de execucao nao o tem.
excludes = ["numpy", "cryptography"]
# `chess` (python-chess) fica FORA do executavel por licenca: e GPL-3.0-ou-
# posterior, e o tabuleiro do editor (ROADMAP 28.8) e conforto opcional. Quem
# roda do fonte e o tem instalado ve o quadro; o `.exe` sai sem ele e a licenca
# do programa nao muda. O codigo importa o pacote na hora e trata a ausencia.
excludes += ["chess"]
# O `setuptools` e do PyInstaller, e nao do programa. Entrava porque `urllib3`
# e `httpx2` tentam `from backports import zstd` (opcional, num `try`) e a
# analise achava esse `backports` na copia que o setuptools traz embutida. O
# custo nao era so de tamanho (130 modulos): junto vinha o gancho
# `pyi_rth_setuptools`, que importava o setuptools inteiro a CADA abertura do
# programa, antes da primeira linha dele — ~0,3 s medidos em 2026-09-24. Sem
# ele o import opcional falha como falha rodando do fonte, e o urllib3 so
# deixa de oferecer zstd ao servidor.
excludes += ["setuptools"]
# As ferramentas do grupo `dev`, para quando o build sair do `.venv` de
# desenvolvimento em vez do ambiente so de execucao que o README manda usar:
# imports opcionais do pydantic (o plugin `pydantic.mypy`), do anyio e da linha
# de comando do httpx2 puxavam o mypy compilado, o pygments e partes do pytest
# para dentro do pacote — 86 MB contra 80 MB, medido em 2026-09-24.
excludes += ["mypy", "pytest", "_pytest", "pygments"]


a = Analysis(
    ["PGN_Tradutor_Pro.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PGN_Tradutor_Pro",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX desligado. Ele reduz o pacote comprimindo os binarios e
    # descomprimindo na carga, e o preco e alto para o que economiza: antivirus
    # tratam executavel empacotado como suspeito, e um falso positivo num
    # programa distribuido por copia de pasta e pior do que 20 MB a mais.
    upx=False,
    # Sem console: e o mesmo ambiente do `pythonw` para o qual o programa foi
    # escrito. Por isso as falhas de carga do glossario vao para um dialogo
    # (garantia S5) e as excecoes de callback tem um relator proprio (C3) — um
    # `print` aqui nao apareceria em lugar nenhum.
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    # O recurso de versao gerado acima. Sem ele o `.exe` sai sem versao nenhuma
    # nas propriedades, e o instalador nao teria de onde ler a dele.
    version=VERSION_INFO if WINDOWS else None,
    # `None` quando o arquivo nao existe: o PyInstaller aceita e usa o icone
    # padrao dele, que e o que o aviso la em cima anuncia.
    icon=ICONE,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="PGN_Tradutor_Pro",
)

# No macOS a pasta do PyInstaller vira um `.app`: e o que o Finder abre com dois
# cliques e o que vai dentro do `.dmg`. Os dados do usuario ficam em
# `~/Library/Application Support/PGN Tradutor Pro` (ver `app_paths`), fora do
# pacote, que o macOS trata como somente leitura.
if MAC:
    app = BUNDLE(
        coll,
        name="PGN Tradutor Pro.app",
        icon=ICONE,
        bundle_identifier="io.github.darcioalberico.pgntradutorpro",
        version=VERSAO,
        info_plist={
            "CFBundleShortVersionString": VERSAO,
            "CFBundleVersion": VERSAO,
            "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.productivity",
        },
    )
