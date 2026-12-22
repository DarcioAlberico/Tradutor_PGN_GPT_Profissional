"""IA local pelo servidor de um programa com janela: LM Studio, Ollama, Jan...

O motor "IA local (interface gráfica)" e o irmao de `local_cli`: o modelo
continua rodando no computador do usuario, sem chave e sem custo por token, mas
quem o serve e o PROGRAMA que o usuario ja abre pela janela. LM Studio, Ollama,
Jan e GPT4All ligam um servidor em `localhost` que fala o protocolo de
`chat/completions` da OpenAI — o mesmo que o ChatGPT e a DeepSeek usam aqui —,
entao o lote vai por HTTP, com o prompt e o esquema do lote de sempre
(`llm_prompt`), e ninguem precisa de linha de comando.

Diferencas que pesam, medidas no LM Studio 0.3:

* O LM Studio RECUSA `response_format: {"type": "json_object"}` ("must be
  'json_schema' or 'text'"). O esquema do lote (`ESQUEMA_DO_LOTE`) vai como
  `json_schema`, que o LM Studio, o Ollama (0.5+) e o llama.cpp transformam em
  gramatica — o modelo pequeno nem consegue escrever fora do formato. Um
  servidor que nao conheca `json_schema` responde 400; ai o pedido e refeito
  SEM o formato e o JSON e garimpado da resposta (`local_cli.extract_batch_json`).
* Nao ha `max_tokens`: o contexto do modelo local e o que o usuario carregou
  (4 mil, 8 mil...), e um limite de 16 mil o ultrapassaria e seria recusado.
* O primeiro lote paga o carregamento do modelo (o LM Studio carrega sob
  demanda), e um modelo na CPU leva minutos num lote: o prazo e de 15 minutos.

Puro de Tk: roda na thread do worker, e os botoes da tela de Configuracoes o
chamam numa thread de fundo.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import requests

# Primeiro lote: o programa carrega o modelo (30-80 s num de 4B); depois, um
# lote de 30 comentarios num modelo de 12B na CPU passa de 5 minutos.
REQUEST_TIMEOUT = 900
# A lista de modelos e local e instantanea; 5 s ja e "o servidor nao esta ligado".
CHECK_TIMEOUT = 5


@dataclass(frozen=True)
class Preset:
    """Um programa conhecido: o endereco do servidor dele e como liga-lo."""

    label: str
    url: str
    model_example: str
    note: str


PRESETS: tuple[Preset, ...] = (
    Preset(
        "LM Studio",
        "http://localhost:1234/v1",
        "google/gemma-3-4b",
        "No LM Studio, abra a aba Developer e ligue \"Status: Running\" (ou rode "
        "`lms server start`). O modelo escolhido é carregado sozinho no primeiro lote.",
    ),
    Preset(
        "Ollama",
        "http://localhost:11434/v1",
        "qwen2.5:7b",
        "O aplicativo do Ollama deixa o servidor ligado enquanto o ícone está na "
        "bandeja; baixe o modelo antes (no aplicativo ou com `ollama pull`).",
    ),
    Preset(
        "Jan",
        "http://localhost:1337/v1",
        "llama3.2-3b-instruct",
        "No Jan, ligue o servidor em Settings > Local API Server e inicie o modelo.",
    ),
    Preset(
        "GPT4All",
        "http://localhost:4891/v1",
        "Llama 3.2 3B Instruct",
        "No GPT4All, marque Settings > Application > Enable Local API Server.",
    ),
)
CUSTOM_PRESET_LABEL = "Personalizado"


_INVALID_URL = "endereço inválido: use http://host:porta/v1, sem senha nem consulta"


class ServerError(ValueError):
    """O endereco nao serve, ou o servidor nao respondeu como devia."""


def normalize_url(url: str) -> str:
    """O endereco limpo, com `/v1` quando o usuario escreveu so host e porta.

    So HTTP(S), sem usuario/senha, consulta ou fragmento — o mesmo cuidado do
    endereco do LibreTranslate. `http://localhost:1234` vira
    `http://localhost:1234/v1`, que e onde os quatro programas servem.
    """
    if not isinstance(url, str) or not url.strip():
        raise ServerError("informe o endereço do servidor (ex.: http://localhost:1234/v1)")
    try:
        partes = urlsplit(url.strip())
    except ValueError as exc:  # `http://[::1`: colchete de IPv6 sem par
        raise ServerError(_INVALID_URL) from exc
    proibidas = (partes.username, partes.password, partes.query, partes.fragment)
    if partes.scheme not in ("http", "https") or not partes.hostname or any(proibidas):
        raise ServerError(_INVALID_URL)
    caminho = partes.path.rstrip("/") or "/v1"
    return urlunsplit((partes.scheme, partes.netloc, caminho, "", ""))


def preset_for_url(url: str) -> str:
    """O rotulo do preset cujo endereco e `url`, ou "Personalizado"."""
    try:
        limpo = normalize_url(url)
    except ServerError:
        return CUSTOM_PRESET_LABEL
    for preset in PRESETS:
        if preset.url == limpo:
            return preset.label
    return CUSTOM_PRESET_LABEL


def is_local(url: str) -> bool:
    """O servidor esta NESTE computador? (`localhost`, 127.x, ::1)."""
    try:
        host = urlsplit(normalize_url(url)).hostname or ""
    except ServerError:
        return False
    if host.lower() in ("localhost", "localhost.localdomain") or host.lower().endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _not_running(url: str) -> str:
    return (
        f"o servidor em {url} não respondeu — abra o programa (LM Studio, Ollama...) "
        "e ligue o servidor local dele"
    )


def list_models(url: str, session: Any = None, timeout: float = CHECK_TIMEOUT) -> list[str]:
    """Os ids que o servidor oferece (`GET /models`), na ordem dele.

    `ServerError` com uma frase para a tela quando o servidor nao esta ligado ou
    responde outra coisa. `session` e para os testes.
    """
    base = normalize_url(url)
    http: Any = session if session is not None else requests.Session()
    try:
        resposta = http.get(f"{base}/models", timeout=timeout, allow_redirects=False)
    except requests.RequestException as exc:
        raise ServerError(_not_running(base)) from exc
    return _model_ids(resposta, base)


def _model_ids(resposta: Any, base: str) -> list[str]:
    """Os ids da resposta de `GET /models`; `ServerError` se ela nao e uma lista."""
    if resposta.status_code != 200:
        raise ServerError(f"o servidor em {base} respondeu HTTP {resposta.status_code} à lista de modelos")
    try:
        dados = resposta.json()
    except ValueError as exc:
        raise ServerError(f"o servidor em {base} não fala o protocolo da OpenAI (resposta não é JSON)") from exc
    itens = dados.get("data") if isinstance(dados, dict) else None
    if not isinstance(itens, list):
        raise ServerError(f"o servidor em {base} não fala o protocolo da OpenAI (sem 'data')")
    return _chat_models(itens)


def _chat_models(itens: list[Any]) -> list[str]:
    ids = [str(item.get("id", "")).strip() for item in itens if isinstance(item, dict)]
    # Os de "embedding" nao conversam: oferece-los so faria o usuario errar.
    return [i for i in dict.fromkeys(ids) if i and "embed" not in i.lower()]


def check_server(url: str, model: str, session: Any = None) -> tuple[bool, str]:
    """`(ok, texto)` do botao "Testar servidor e modelo": nada e gravado nem traduzido."""
    try:
        base = normalize_url(url)
        modelos = list_models(base, session)
    except ServerError as exc:
        return False, str(exc)
    modelo = (model or "").strip()
    if not modelos:
        return False, f"o servidor em {base} está ligado, mas não oferece nenhum modelo — baixe um no programa"
    if not modelo:
        return False, "servidor ligado; escolha o modelo (botão \"Buscar modelos\")"
    if modelo not in modelos:
        mostrados = ", ".join(modelos[:8]) + (", …" if len(modelos) > 8 else "")
        return False, f"o servidor não tem o modelo '{modelo}' (tem: {mostrados})"
    return True, f"servidor ligado em {base}; modelo {modelo} disponível"
