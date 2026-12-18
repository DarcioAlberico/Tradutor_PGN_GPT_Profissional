"""IA local por linha de comando: um programa instalado faz o papel da API.

O motor "IA local (linha de comando)" usa o MESMO prompt e o MESMO lote JSON
de Claude, ChatGPT e DeepSeek (`llm_prompt`), so que em vez de uma requisicao
HTTP ele roda um comando configurado pelo usuario — `lms chat`, do LM Studio,
ou `ollama run` — com o prompt inteiro na ENTRADA PADRAO e le a resposta na
saida padrao. Sem chave, sem rede, sem custo por token: o modelo roda no
computador do usuario.

Por que stdin, e nao o prompt como argumento: o bloco de sistema leva todas as
regras automaticas do glossario do par, e o lote JSON chega a ~5 mil
caracteres. No Windows a linha de comando inteira tem teto de 32.767
caracteres, e um glossario grande passaria disso.

O comando e um modelo de texto com `{modelo}` no lugar do nome do modelo:

    lms chat {modelo} -y --ttl 900
    ollama run {modelo} --format json

A saida dos programas de chat nao e so a resposta: o `lms` escreve o progresso
do carregamento e codigos ANSI (`ESC[K`), modelos de raciocinio embrulham o
pensamento em `<think>...</think>`, e os pequenos gostam de cercar o JSON com
```json. `extract_batch_json` tira tudo isso e devolve o primeiro objeto JSON
que tem `itens` — a validacao do lote (B5) continua sendo a de `validar_lote`.

Puro de Tk: roda na thread do worker, e o botao "Testar" da tela de
Configuracoes o chama numa thread de fundo.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

MODEL_PLACEHOLDERS = ("{modelo}", "{model}")

# Um modelo local na CPU pode levar minutos num lote — e o primeiro lote paga
# o carregamento do modelo (o `lms` levou 30-80 s so para carregar um de 4B).
CLI_TIMEOUT = 900
CHECK_TIMEOUT = 30
# O fim da resposta que entra numa mensagem de erro: o bastante para o usuario
# reconhecer o problema, sem despejar o lote inteiro no log.
ERROR_TAIL_CHARS = 300


@dataclass(frozen=True)
class Preset:
    """Um programa conhecido: o comando pronto e um exemplo de modelo."""

    label: str
    command: str
    model_example: str
    note: str


PRESETS: tuple[Preset, ...] = (
    Preset(
        "LM Studio (lms)",
        "lms chat {modelo} -y --ttl 900",
        "google/gemma-3-4b",
        "`lms ls` lista os modelos baixados; `--ttl 900` mantém o modelo na "
        "memória entre os lotes (sem ele, cada lote recarrega o modelo).",
    ),
    Preset(
        "Ollama",
        "ollama run {modelo} --format json",
        "qwen2.5:7b",
        "`ollama list` lista os modelos baixados; `--format json` obriga a "
        "resposta a ser JSON.",
    ),
)
CUSTOM_PRESET_LABEL = "Personalizado"


def preset_for_command(command: str) -> str:
    """O rotulo do preset cujo comando e `command`, ou "Personalizado"."""
    limpo = " ".join((command or "").split())
    for preset in PRESETS:
        if preset.command == limpo:
            return preset.label
    return CUSTOM_PRESET_LABEL


class CommandError(ValueError):
    """O comando configurado nao pode ser usado (vazio, sem modelo, nao achado)."""


def split_command(template: str, model: str) -> list[str]:
    """O comando como lista de argumentos, com o modelo no lugar de `{modelo}`.

    No Windows, `shlex` em modo POSIX comeria as barras invertidas de um
    caminho (`C:\\Programas\\lms.exe`); o modo nao-POSIX as preserva, mas
    devolve as aspas junto do argumento — e aqui elas sao tiradas.
    """
    texto = (template or "").strip()
    if not texto:
        raise CommandError("nenhum comando configurado")
    partes = _shell_words(texto)
    modelo = (model or "").strip()
    usa_modelo = any(marca in parte for parte in partes for marca in MODEL_PLACEHOLDERS)
    if usa_modelo and not modelo:
        raise CommandError("o comando usa {modelo}, mas nenhum modelo foi informado")
    return [_with_model(parte, modelo) for parte in partes]


def _shell_words(texto: str) -> list[str]:
    posix = os.name != "nt"
    try:
        partes = shlex.split(texto, posix=posix)
    except ValueError as exc:
        raise CommandError(f"comando mal formado: {exc}") from exc
    if not posix:
        partes = [_unquote(p) for p in partes]
    return partes


def _unquote(parte: str) -> str:
    """Tira as aspas de fora que o `shlex` nao-POSIX deixa no argumento."""
    return parte[1:-1] if len(parte) >= 2 and parte[0] == parte[-1] and parte[0] in "\"'" else parte


def _with_model(parte: str, modelo: str) -> str:
    for marca in MODEL_PLACEHOLDERS:
        parte = parte.replace(marca, modelo)
    return parte


def resolve_executable(argv: list[str]) -> str | None:
    """O caminho do programa, procurado no PATH como o terminal faria."""
    if not argv:
        return None
    programa = argv[0]
    if os.path.isabs(programa) or os.sep in programa or (os.altsep and os.altsep in programa):
        return programa if os.path.isfile(programa) else None
    return shutil.which(programa)


def executable_name(argv: list[str]) -> str:
    """`lms`, `ollama`... o nome do programa sem pasta nem extensao."""
    if not argv:
        return ""
    return os.path.splitext(os.path.basename(argv[0]))[0].lower()


def command_available(template: str, model: str = "") -> bool:
    """O comando esta configurado e o programa existe nesta maquina?"""
    try:
        argv = split_command(template, model or "modelo")
    except CommandError:
        return False
    return resolve_executable(argv) is not None


# ------------------------------------------------------------------ execucao


@dataclass
class CliResult:
    """O que o programa fez: saida, erros, codigo, e se estourou/foi cancelado."""

    stdout: str
    stderr: str
    returncode: int | None
    timed_out: bool = False
    canceled: bool = False


def _creation_flags() -> int:
    # Empacotado com `pythonw`, cada chamada abriria um console piscando.
    if sys.platform.startswith("win"):
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def run_cli(
    argv: list[str],
    prompt: str,
    timeout: float = CLI_TIMEOUT,
    should_cancel: Callable[[], bool] | None = None,
    popen: Callable[..., Any] = subprocess.Popen,
) -> CliResult:
    """Roda `argv` com `prompt` na entrada padrao; devolve o que ele escreveu.

    O `communicate` roda numa thread para esta funcao poder olhar o
    cancelamento e o prazo a cada 0,2 s e matar o programa — um modelo local
    travado nao pode prender o "Cancelar" da janela por 15 minutos.
    """
    executavel = resolve_executable(argv)
    if executavel is None:
        raise FileNotFoundError(argv[0] if argv else "")
    ambiente = dict(os.environ, PYTHONIOENCODING="utf-8", NO_COLOR="1")
    processo = popen(
        [executavel, *argv[1:]],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=_creation_flags(),
        env=ambiente,
    )
    saida: dict[str, Any] = {}

    def conversar() -> None:
        try:
            saida["out"], saida["err"] = processo.communicate(prompt.encode("utf-8"))
        except Exception as exc:  # pragma: no cover - o processo morreu no meio
            saida["exc"] = exc

    conversa = threading.Thread(target=conversar, daemon=True)
    conversa.start()
    estourou, cancelado = _watch(conversa, processo, timeout, should_cancel)
    return CliResult(
        stdout=_decode(saida.get("out")),
        stderr=_decode(saida.get("err")),
        returncode=processo.poll(),
        timed_out=estourou,
        canceled=cancelado,
    )


def _watch(
    conversa: threading.Thread, processo: Any, timeout: float, should_cancel: Callable[[], bool] | None
) -> tuple[bool, bool]:
    """Acompanha a conversa a cada 0,2 s; mata o programa no prazo ou no cancelamento.

    Devolve `(estourou, cancelado)`.
    """
    limite = time.monotonic() + timeout
    estourou = cancelado = False
    while conversa.is_alive():
        conversa.join(0.2)
        if not conversa.is_alive():
            break
        if should_cancel is not None and should_cancel():
            cancelado = True
        elif time.monotonic() > limite:
            estourou = True
        if cancelado or estourou:
            _kill(processo)
            conversa.join(10)
            break
    return estourou, cancelado


def _kill(processo: Any) -> None:
    try:
        processo.kill()
    except OSError:
        pass


def _decode(dados: bytes | None) -> str:
    if not dados:
        return ""
    try:
        return dados.decode("utf-8")
    except UnicodeDecodeError:
        # Um programa que escreve na pagina de codigo do console (cp1252/cp850)
        # ainda devolve o JSON legivel; os acentos e que podem vir trocados.
        return dados.decode("utf-8", errors="replace")


# ------------------------------------------------------------- a resposta

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE = re.compile(r"```(?:json)?", re.IGNORECASE)


def clean_output(texto: str) -> str:
    """A saida sem codigos ANSI, sem o pensamento do modelo e sem cercas ```."""
    texto = _ANSI.sub("", texto or "")
    # O `lms` redesenha a linha do progresso com \r. Virar quebra de linha, e
    # nao "apagar o que vem antes do \r" como o terminal faria: um \r escrito
    # DEPOIS da resposta, na mesma linha, apagaria o JSON. O progresso vira
    # linhas soltas, que a extracao ignora (ela so procura objetos JSON).
    texto = texto.replace("\r\n", "\n").replace("\r", "\n")
    texto = _THINK.sub("", texto)
    return _FENCE.sub("", texto)


def _is_answer(objeto: Any) -> bool:
    """Um `{"itens": [...]}` em que algum item traz `traducao` — a RESPOSTA.

    O lote de ENTRADA tambem e `{"itens": [...]}`, com `texto` no lugar de
    `traducao`, e um programa que ecoa o prompt o escreve antes da resposta.
    """
    if not isinstance(objeto, dict):
        return False
    itens = objeto.get("itens")
    return isinstance(itens, list) and any(
        isinstance(item, dict) and "traducao" in item for item in itens
    )


def extract_batch_json(texto: str) -> str | None:
    """O ULTIMO objeto JSON da saida que e a resposta do lote, como texto; ou `None`.

    O ultimo, e nao o primeiro: o eco do prompt (quando o programa o faz) vem
    antes, e um modelo que se corrige no meio da resposta deixa a versao boa
    no fim.
    """
    limpo = clean_output(texto)
    decodificador = json.JSONDecoder()
    achado = None
    inicio = limpo.find("{")
    while inicio != -1:
        try:
            objeto, fim = decodificador.raw_decode(limpo, inicio)
        except json.JSONDecodeError:
            inicio = limpo.find("{", inicio + 1)
            continue
        if _is_answer(objeto):
            achado = objeto
            inicio = limpo.find("{", fim)
        else:
            inicio = limpo.find("{", inicio + 1)
    return None if achado is None else json.dumps(achado, ensure_ascii=False)


def error_tail(texto: str) -> str:
    """As ultimas linhas uteis de um erro, curtas o bastante para o log."""
    limpo = clean_output(texto).strip()
    if len(limpo) > ERROR_TAIL_CHARS:
        limpo = "…" + limpo[-ERROR_TAIL_CHARS:]
    return " ".join(limpo.split())


# ------------------------------------------------------------- conferencia


# O subcomando que lista os modelos baixados, por programa.
_LIST_SUBCOMMANDS = {"lms": "ls", "ollama": "list"}


def _list_models(argv: list[str]) -> list[str] | None:
    """Os modelos que o programa diz ter baixado, quando ele sabe dizer."""
    listar = _LIST_SUBCOMMANDS.get(executable_name(argv))
    if listar is None:
        return None
    try:
        resultado = run_cli([argv[0], listar], "", timeout=CHECK_TIMEOUT)
    except OSError:
        return None
    if resultado.returncode != 0 or resultado.timed_out:
        return None
    return _model_names(resultado.stdout)


def _model_names(saida: str) -> list[str]:
    """A primeira coluna de cada linha da lista, sem cabecalhos nem tracejados."""
    modelos = []
    for linha in clean_output(saida).splitlines():
        campos = linha.split()
        if not campos:
            continue
        primeiro = campos[0]
        if primeiro.upper() in ("LLM", "NAME", "EMBEDDING", "YOU") or primeiro.startswith("-"):
            continue
        modelos.append(primeiro)
    return modelos


def check_command(template: str, model: str) -> tuple[bool, str]:
    """`(ok, texto)` para o botao "Testar": o programa existe e tem o modelo?

    Nao manda prompt nenhum — carregar um modelo de 12B so para testar levaria
    um minuto. Confere que o comando se monta, que o programa esta no PATH e,
    para `lms` e `ollama`, que o modelo esta na lista dos baixados.
    """
    try:
        argv = split_command(template, model)
    except CommandError as exc:
        return False, str(exc)
    caminho = resolve_executable(argv)
    if caminho is None:
        return False, f"programa '{argv[0]}' não encontrado no PATH"
    modelos = _list_models([caminho, *argv[1:]])
    modelo = (model or "").strip()
    if modelos is None or not modelo:
        return True, f"programa encontrado: {caminho}"
    return _model_downloaded(modelo, modelos)


def _model_downloaded(modelo: str, modelos: list[str]) -> tuple[bool, str]:
    """O modelo esta na lista, pelo nome ou com etiqueta (`:8b`) ou variante (`@q4`)?"""
    if any(m == modelo or m.startswith(modelo + ":") or m.startswith(modelo + "@") for m in modelos):
        return True, f"programa encontrado e modelo {modelo} baixado"
    mostrados = ", ".join(modelos[:8]) + (", …" if len(modelos) > 8 else "")
    return False, f"modelo '{modelo}' não está entre os baixados ({mostrados or 'nenhum'})"
