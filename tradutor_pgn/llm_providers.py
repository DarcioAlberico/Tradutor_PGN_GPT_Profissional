"""Os provedores de modelo de linguagem (ROADMAP 28.7): Claude, ChatGPT e DeepSeek.

Tres nomes, dois protocolos: o Claude fala pela API da Anthropic (SDK
`anthropic`, com `output_config` para a resposta vir no esquema do lote e
`cache_control` no bloco de sistema); ChatGPT e DeepSeek falam pelo MESMO
protocolo de `chat/completions` (a DeepSeek o adotou de proposito), por
`requests` — sem SDK de terceiro no `.exe`.

**A costura com o worker e a mesma do Google.** O worker monta o lote como
texto com ` ||| ` entre os comentarios, chama UMA funcao e divide a resposta
pelo mesmo separador (B1/B2). O provedor de modelo recebe esse texto, separa
os comentarios, manda um JSON numerado (`llm_prompt`), confere cada id
exatamente uma vez (B5) e devolve os pedacos juntados de novo pelo separador.
O que faltou no JSON volta como pedaco VAZIO — e o `misaligned_batch_part`
do worker acusa o vazio como desalinhamento e reenvia aquele comentario
sozinho, como ja faz com o Google. Nada do pipeline muda de lugar: mascara
X1 antes, regras automaticas, correcao de lances e prosa depois, disjuntor,
cancelamento — e os 70 pontos dos testes que substituem
`translation_worker.translate_text` continuam valendo, porque o worker
resolve o nome na chamada.

**Chave e custo, o que o log ve**: a chave so aparece como `****wxyz` (K1);
no fim da execucao o worker escreve quantas requisicoes e tokens o modelo
gastou. Um erro de autenticacao (401) e FATAL para a execucao: o provedor
para de chamar a API na hora e devolve `None` a cada lote, e o disjuntor do
worker (B3) encerra a execucao com o motivo no log — insistir seria pagar
por 40 requisicoes que ninguem vai atender.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from collections.abc import Sequence
from typing import Any, Protocol

import requests

from . import local_cli, local_server
from .api_keys import load_api_key, mask_api_key
from .llm_prompt import (
    ESQUEMA_DO_LOTE,
    mensagem_do_lote,
    prompt_de_sistema,
    regras_automaticas_em_texto,
    sugestoes_para_o_lote,
    validar_lote,
)
from .provider_privacy import PROVIDER_ENDPOINTS
from .settings import (LLM_DEFAULTS, TRANSLATION_PROVIDER_DEEP, TRANSLATION_PROVIDER_GOOGLE, TRANSLATION_PROVIDER_GOOGLE_CLOUD,
                       TRANSLATION_PROVIDER_IDS, TRANSLATION_PROVIDER_LIBRE, TRANSLATION_PROVIDER_LOCAL_CLI,
                       TRANSLATION_PROVIDER_LOCAL_SERVER, load_settings, read_llm_settings)
from .translation_api import RETRYABLE_STATUS, CancelFlag, LogMessage, retry_delay_seconds

GOOGLE_PROVIDER = TRANSLATION_PROVIDER_GOOGLE

# Comprimento maximo da resposta — o MESMO do piloto (`MAX_TOKENS = 16000`),
# que e o numero em que os zero lotes cortados foram medidos. Um lote do
# worker tem ate ~4.800 caracteres de entrada (BATCH_MAX_CHARS) e a traducao
# raramente passa do dobro, mas o limite conta tambem o pensamento do modelo
# (adaptativo por padrao no Opus 5; os `reasoning tokens` da OpenAI entram em
# `max_completion_tokens`), e 8 mil era metade do que o piloto deu.
MAX_OUTPUT_TOKENS = 16000

# Os motivos de uma chamada sem texto. `cut` e `refusal` sao do CONTEUDO — o
# lote e dividido ao meio e tentado de novo (B1); os outros sao do transporte
# ou da conta, e voltam `None` ao worker, que os trata como a rede caida.
REASON_OK = "ok"
REASON_CUT = "cut"
REASON_REFUSAL = "refusal"
REASON_ERROR = "error"
REQUEST_TIMEOUT = 120
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class ProviderSpec:
    """O que a tela, o dialogo e o worker sabem de cada provedor."""

    id: str
    label: str
    env_var: str
    default_model: str
    kind: str  # "anthropic" | "openai" | "cli" | "local_http"
    base_url: str = ""
    # O nome do campo de limite de saida no `chat/completions`: a OpenAI
    # aposentou `max_tokens` nos modelos novos; a DeepSeek ainda o usa.
    max_tokens_field: str = "max_tokens"
    console_url: str = ""

    @property
    def is_local(self) -> bool:
        """O modelo roda NESTE computador: sem chave, sem custo por token."""
        return self.kind in ("cli", "local_http")


PROVIDERS: dict[str, ProviderSpec] = {
    "anthropic": ProviderSpec(
        id="anthropic",
        label="Claude (Anthropic)",
        env_var="ANTHROPIC_API_KEY",
        default_model=LLM_DEFAULTS["anthropic_model"],
        kind="anthropic",
        base_url=PROVIDER_ENDPOINTS["anthropic"],
        console_url="https://console.anthropic.com/",
    ),
    "openai": ProviderSpec(
        id="openai",
        label="ChatGPT (OpenAI)",
        env_var="OPENAI_API_KEY",
        default_model=LLM_DEFAULTS["openai_model"],
        kind="openai",
        base_url=PROVIDER_ENDPOINTS["openai"],
        max_tokens_field="max_completion_tokens",
        console_url="https://platform.openai.com/",
    ),
    "deepseek": ProviderSpec(
        id="deepseek",
        label="DeepSeek",
        env_var="DEEPSEEK_API_KEY",
        default_model=LLM_DEFAULTS["deepseek_model"],
        kind="openai",
        base_url=PROVIDER_ENDPOINTS["deepseek"],
        console_url="https://platform.deepseek.com/",
    ),
    # Sem chave e sem rede: um programa instalado (LM Studio, Ollama...) recebe
    # o prompt na entrada padrao e responde na saida (ver `local_cli`).
    TRANSLATION_PROVIDER_LOCAL_CLI: ProviderSpec(
        id=TRANSLATION_PROVIDER_LOCAL_CLI,
        label="IA local (linha de comando)",
        env_var="",
        default_model=LLM_DEFAULTS["local_cli_model"],
        kind="cli",
    ),
    # O mesmo modelo local, servido pelo programa de janela (LM Studio, Ollama,
    # Jan, GPT4All) no `localhost` dele, pelo protocolo da OpenAI (ver
    # `local_server`). Sem chave e sem linha de comando.
    TRANSLATION_PROVIDER_LOCAL_SERVER: ProviderSpec(
        id=TRANSLATION_PROVIDER_LOCAL_SERVER,
        label="IA local (interface gráfica: LM Studio, Ollama, Jan)",
        env_var="",
        default_model=LLM_DEFAULTS["local_server_model"],
        kind="local_http",
    ),
}
PROVIDER_ORDER = tuple(PROVIDERS)
# Os que se usam com chave de API — a secao "Modelos de linguagem" da tela de
# Configuracoes e o "Testar chaves" so tratam destes.
API_PROVIDERS: dict[str, ProviderSpec] = {
    pid: spec for pid, spec in PROVIDERS.items() if not spec.is_local
}
COMMAND_SETTING_KEY = "local_cli_command"
SERVER_URL_SETTING_KEY = "local_server_url"
# O arquivo de configuracoes valida o motor gravado sem importar este modulo;
# as duas listas tem de dizer o mesmo.
assert (GOOGLE_PROVIDER, TRANSLATION_PROVIDER_DEEP, TRANSLATION_PROVIDER_LIBRE, TRANSLATION_PROVIDER_GOOGLE_CLOUD,
        *PROVIDER_ORDER) == TRANSLATION_PROVIDER_IDS


def model_setting_key(provider_id: str) -> str:
    """A chave de `settings.LLM_DEFAULTS` com o modelo deste provedor."""
    return f"{provider_id}_model"


def provider_label(provider_id: str) -> str:
    """O nome de exibicao; "Google" para o motor de sempre."""
    if provider_id in PROVIDERS:
        return PROVIDERS[provider_id].label
    if provider_id == TRANSLATION_PROVIDER_GOOGLE_CLOUD:
        return "Google Cloud Translation (oficial)"
    return "Google (gratuito)"


def configured_providers() -> list[str]:
    """Os provedores com chave em uso (ambiente ou arquivo), na ordem da tela.

    Inclui o Google Cloud Translation oficial (RG-001), que tambem so existe
    com a chave do usuario."""
    from .google_cloud_translation import ENV_VAR as GOOGLE_CLOUD_ENV

    google_cloud = [TRANSLATION_PROVIDER_GOOGLE_CLOUD] if load_api_key(
        TRANSLATION_PROVIDER_GOOGLE_CLOUD, GOOGLE_CLOUD_ENV) else []
    configurados = google_cloud + [
        spec.id
        for spec in API_PROVIDERS.values()
        if load_api_key(spec.id, spec.env_var)
    ]
    # A IA local nao tem chave: esta "configurada" quando o comando esta
    # gravado e o programa existe nesta maquina.
    llm = read_llm_settings(load_settings())
    if local_cli.command_available(llm[COMMAND_SETTING_KEY], llm[model_setting_key(TRANSLATION_PROVIDER_LOCAL_CLI)]):
        configurados.append(TRANSLATION_PROVIDER_LOCAL_CLI)
    # O servidor local esta "configurado" com endereco e modelo gravados. Nao
    # se pergunta ao servidor aqui: o dialogo abre na thread da interface, e no
    # Windows uma porta fechada em localhost demora ~2 s para recusar. Quem
    # confere se ele esta ligado e `build_translator`, ao iniciar.
    if llm[SERVER_URL_SETTING_KEY] and llm[model_setting_key(TRANSLATION_PROVIDER_LOCAL_SERVER)]:
        configurados.append(TRANSLATION_PROVIDER_LOCAL_SERVER)
    return configurados


def anthropic_sdk_available() -> bool:
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def _cancelled(cancel_flag: CancelFlag | None) -> bool:
    return cancel_flag is not None and cancel_flag.is_set()


def _aligned_contexts(contexts: Sequence[tuple[str, str]] | None, total: int) -> list[tuple[str, str]]:
    """Um contexto por item; se a lista nao casa com o lote, todos em branco."""
    contextos = list(contexts or [])
    if len(contextos) != total:
        return [("", "")] * total
    return contextos


def _local_cli_command(command: str | None) -> str:
    """O comando da IA local: o explicito (testes) ou o das configuracoes."""
    return command if command is not None else read_llm_settings(load_settings())[COMMAND_SETTING_KEY]


def _local_server_url(server_url: str | None) -> str:
    """O endereco do servidor local: o explicito ou o das configuracoes."""
    return server_url if server_url is not None else read_llm_settings(load_settings())[SERVER_URL_SETTING_KEY]


class ChatClient(Protocol):
    """O que um cliente de `chat/completions` precisa ter: `post` (o lote) e
    `get` (a conferencia de chave e modelo)."""

    def post(self, url: str, **kwargs: Any) -> requests.Response: ...

    def get(self, url: str, **kwargs: Any) -> requests.Response: ...


@dataclass
class Usage:
    """Contagem do que a execucao gastou, para o resumo e o custo do log.

    `input_tokens` e a entrada que o provedor cobrou INTEIRA — fora do cache
    — nos dois protocolos: a Anthropic ja separa leitura e escrita do cache na
    resposta, e do `prompt_tokens` da OpenAI/DeepSeek (que inclui o cache) o
    provedor desconta os `cached_tokens`. E o que deixa `llm_costs.actual_cost`
    fazer uma conta so para os tres.
    """

    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    failures: int = 0
    problems: list[str] = field(default_factory=list)

    def summary(self) -> str:
        cache = f", {self.cache_read_tokens} lidos do cache" if self.cache_read_tokens else ""
        if self.cache_write_tokens:
            cache += f", {self.cache_write_tokens} escritos no cache"
        return (
            f"{self.requests} requisicao(oes), {self.input_tokens} tokens de entrada"
            f"{cache}, {self.output_tokens} de saida, {self.failures} falha(s)"
        )


class LLMTranslator:
    """Um provedor pronto para traduzir: modelo, chave, prompt e contadores.

    `translate(text, ...)` tem a forma de `translation_api.translate_text` do
    ponto de vista do worker: texto (um comentario, ou varios com ` ||| `),
    log e flag de cancelamento; devolve o texto traduzido ou `None`.
    """

    def __init__(
        self,
        spec: ProviderSpec,
        model: str,
        api_key: str,
        source_language: str,
        target_language: str,
        automatic_rules: list[Any] | None = None,
        suggestion_rules: list[Any] | None = None,
        command: str = "",
        server_url: str = "",
    ) -> None:
        self.spec = spec
        self.model = model or spec.default_model
        self.api_key = api_key
        # So a IA local usa: o modelo de comando, com `{modelo}` (ver `local_cli`).
        self.command = command
        # So a IA local pelo servidor usa: o endereco `.../v1` do programa.
        self.server_url = server_url
        # O esquema do lote vai como `json_schema` ate o servidor recusar (400).
        self._server_schema = True
        self.source_language = source_language
        self.target_language = target_language
        self.suggestion_rules = list(suggestion_rules or [])
        self.system_blocks = [prompt_de_sistema(source_language, target_language)]
        regras = regras_automaticas_em_texto(automatic_rules or [])
        if regras:
            self.system_blocks.append(regras)
        self.usage = Usage()
        # Depois de um 401 ninguem mais e chamado (ver o docstring do modulo).
        self.fatal_error: str | None = None
        self._client: Any = None
        # O que o ultimo lote dividido traduziu, por texto enviado: quando o
        # worker reenvia sozinho um item que ja saiu certo de uma das metades,
        # a resposta vem daqui, sem requisicao (ver `_translate_parts`).
        self._divided: dict[str, str] = {}

    def forget(self, text: str) -> None:
        """Esquece a resposta do lote para `text`: o proximo pedido vai ao modelo.

        E o reenvio do portao de ancoras (T6) no worker: o comentario cujo
        lance o modelo reescreveu volta sozinho para uma segunda chance, e sem
        isto `translate_batch` o atendia da memoria do lote com a MESMA
        traducao recusada — as "duas tentativas" eram uma so.
        """
        self._divided.pop(text, None)

    # ------------------------------------------------------------ identidade

    @property
    def run_label(self) -> str:
        """O nome gravado na execucao (Z5): `anthropic:claude-opus-5`."""
        return f"{self.spec.id}:{self.model}"

    def describe(self) -> str:
        """A linha do log ao iniciar — com a chave mascarada (K1)."""
        if self.spec.kind == "cli":
            return (
                f"Motor: {self.spec.label}, modelo {self.model or '(o do comando)'}, "
                f"comando: {self.command}"
            )
        if self.spec.kind == "local_http":
            return f"Motor: {self.spec.label}, modelo {self.model}, servidor {self.server_url}"
        return (
            f"Motor: {self.spec.label}, modelo {self.model}, "
            f"chave {mask_api_key(self.api_key)}."
        )

    # -------------------------------------------------------------- traducao

    def translate(
        self,
        text: str,
        target_language: str,
        log_message: LogMessage | None = None,
        cancel_flag: CancelFlag | None = None,
        contexts: Sequence[tuple[str, str]] | None = None,
        **_ignored: Any,
    ) -> str | None:
        """UM comentario traduzido, ou `None`.

        RG-028: o texto e sempre um item so — um `|||` legitimo dentro do
        comentario nao o reparte mais. Lotes vao por `translate_batch`, como
        lista estruturada. `contexts` e o lance anterior e o seguinte (uma
        tupla na lista); sem ele os campos vao vazios, como o prompt admite.
        """
        traduzidas = self.translate_batch([text], target_language, log_message, cancel_flag, contexts)
        if not traduzidas:
            return None
        return traduzidas[0] or None

    def translate_batch(
        self,
        parts: Sequence[str],
        target_language: str,
        log_message: LogMessage | None = None,
        cancel_flag: CancelFlag | None = None,
        contexts: Sequence[tuple[str, str]] | None = None,
    ) -> list[str] | None:
        """Traduz comentarios individualizados, preservando separadores literais."""
        if not parts or self.fatal_error is not None:
            return None
        if _cancelled(cancel_flag):
            return None
        partes = list(parts)
        contextos = _aligned_contexts(contexts, len(partes))
        ja_traduzida = self._from_last_division(partes)
        if ja_traduzida is not None:
            return ja_traduzida
        traduzidas = self._translate_parts(partes, contextos, log_message, cancel_flag)
        if traduzidas is None or not any(traduzidas):
            return None
        # O que faltou volta vazio: o worker ve o vazio como parte deslocada e
        # reenvia o comentario sozinho — o mesmo caminho do lote desalinhado.
        return [t or "" for t in traduzidas]

    def _from_last_division(self, partes: list[str]) -> list[str] | None:
        """O item sozinho que ja saiu certo do ultimo lote dividido; um lote novo esquece o anterior.

        Uma vez so: um segundo pedido do mesmo texto e um reenvio de verdade.
        """
        if len(partes) == 1 and partes[0] in self._divided:
            return [self._divided.pop(partes[0])]
        if len(partes) > 1:
            self._divided = {}
        return None

    def _translate_parts(
        self,
        partes: list[str],
        contextos: list[tuple[str, str]],
        log_message: LogMessage | None,
        cancel_flag: CancelFlag | None,
    ) -> list[str | None] | None:
        """Uma requisicao para `partes`; cortada ou recusada, duas metades.

        Devolve a traducao de cada parte (`None` na que falhou sozinha), ou
        `None` quando o transporte falhou — ai o worker faz o que faz com a
        rede caida (B3). A resposta cortada por `max_tokens` e a recusa sao
        problemas do CONTEUDO do lote, nao da conexao: o lote e dividido ao
        meio e cada metade tentada de novo, ate o item sozinho (a regra B1,
        pela API que a exige). Isola o item que o modelo recusa sem perder os
        outros, e um lote longo demais custa duas requisicoes em vez de uma
        por item. As metades que deram certo ficam em `_divided`: quando o
        worker reenviar sozinho os itens do lote (a parte vazia e
        desalinhamento para ele), os que ja tem traducao nao pagam de novo.
        """
        if _cancelled(cancel_flag):
            return None
        itens = [
            {"id": n, "texto": parte, "antes": antes, "depois": depois}
            for n, (parte, (antes, depois)) in enumerate(zip(partes, contextos), start=1)
        ]
        sugestoes = sugestoes_para_o_lote(partes, self.suggestion_rules)
        resposta, motivo = self._call(mensagem_do_lote(itens, sugestoes), log_message, cancel_flag)
        if resposta is None:
            traduzidas = self._split_and_retry(motivo, partes, contextos, log_message, cancel_flag)
        else:
            traduzidas = self._read_answer(resposta, len(partes), log_message)
        if traduzidas is None:
            return None
        for parte, traducao in zip(partes, traduzidas):
            if traducao:
                self._divided[parte] = traducao
        return traduzidas

    def _split_and_retry(
        self,
        motivo: str,
        partes: list[str],
        contextos: list[tuple[str, str]],
        log_message: LogMessage | None,
        cancel_flag: CancelFlag | None,
    ) -> list[str | None] | None:
        """Sem resposta: cortada ou recusada, cada metade de novo (B1); o resto e `None`."""
        if motivo not in (REASON_CUT, REASON_REFUSAL):
            return None
        if len(partes) == 1:
            return [None]
        meio = len(partes) // 2
        if log_message:
            log_message(
                f"  - {self.spec.label}: lote de {len(partes)} itens dividido em "
                f"{meio} + {len(partes) - meio}"
            )
        esquerda = self._translate_parts(partes[:meio], contextos[:meio], log_message, cancel_flag)
        if esquerda is None:
            return None
        direita = self._translate_parts(partes[meio:], contextos[meio:], log_message, cancel_flag)
        if direita is None:
            return None
        return esquerda + direita

    def _read_answer(
        self, resposta: str, total: int, log_message: LogMessage | None
    ) -> list[str | None] | None:
        """A traducao de cada id, na ordem; `None` se nenhum id veio."""
        por_id, problemas = validar_lote(resposta, range(1, total + 1))
        if problemas and log_message:
            log_message(f"  - {self.spec.label}: {'; '.join(problemas[:3])}")
            self.usage.problems.extend(problemas)
        if not por_id:
            return None
        return [por_id.get(n) for n in range(1, total + 1)]

    def _call(
        self, mensagem: str, log_message: LogMessage | None, cancel_flag: CancelFlag | None
    ) -> tuple[str | None, str]:
        """`(texto, motivo)`: o texto da resposta e `REASON_OK`, ou `None` e por que."""
        if self.spec.kind == "anthropic":
            return self._call_anthropic(mensagem, log_message)
        if self.spec.kind == "cli":
            return self._call_cli(mensagem, log_message, cancel_flag)
        if self.spec.kind == "local_http":
            return self._call_local_server(mensagem, log_message, cancel_flag)
        return self._call_chat_completions(mensagem, log_message, cancel_flag)

    # ------------------------------------------------------------- IA local

    def _call_cli(
        self, mensagem: str, log_message: LogMessage | None, cancel_flag: CancelFlag | None
    ) -> tuple[str | None, str]:
        """O lote pela linha de comando: prompt na entrada, JSON na saida.

        Uma resposta sem o JSON do lote e tratada como CORTADA: o lote e
        dividido ao meio e tentado de novo (B1). E o que um modelo pequeno
        precisa — ele se perde num lote de 30 itens e acerta um de 5.
        """
        try:
            argv = local_cli.split_command(self.command, self.model)
        except local_cli.CommandError as exc:
            self._fatal(f"comando da IA local inválido: {exc}", log_message)
            return None, REASON_ERROR
        prompt = (
            "\n\n".join(self.system_blocks)
            + "\n\n"
            + mensagem
            + "\n\nResponda SOMENTE com o objeto JSON {\"itens\": [...]}, sem texto "
            "antes ou depois e sem ```."
        )
        self.usage.requests += 1
        try:
            resultado = local_cli.run_cli(
                argv, prompt,
                should_cancel=(cancel_flag.is_set if cancel_flag is not None else None),
            )
        except FileNotFoundError:
            self._fatal(f"programa '{argv[0]}' da IA local não encontrado", log_message)
            return None, REASON_ERROR
        except OSError as exc:
            self._fatal(f"não foi possível iniciar a IA local ({exc})", log_message)
            return None, REASON_ERROR
        return self._read_cli_result(resultado, log_message)

    def _read_cli_result(
        self, resultado: local_cli.CliResult, log_message: LogMessage | None
    ) -> tuple[str | None, str]:
        if resultado.canceled:
            return None, REASON_ERROR
        if resultado.timed_out:
            self._failure(
                f"a IA local não respondeu em {local_cli.CLI_TIMEOUT} s", log_message
            )
            return None, REASON_CUT
        if resultado.returncode not in (0, None):
            detalhe = local_cli.error_tail(resultado.stderr or resultado.stdout)
            self._failure(
                f"a IA local terminou com código {resultado.returncode}: {detalhe}", log_message
            )
            return None, REASON_ERROR
        json_do_lote = local_cli.extract_batch_json(resultado.stdout)
        if json_do_lote is None:
            self._failure(
                "a IA local não devolveu o JSON do lote: "
                + (local_cli.error_tail(resultado.stdout) or "saída vazia"),
                log_message,
            )
            return None, REASON_CUT
        return json_do_lote, REASON_OK

    # ------------------------------------------------- IA local (servidor)

    def _post_cancelable(
        self, url: str, corpo: dict[str, Any], cancel_flag: CancelFlag | None
    ) -> tuple[requests.Response | None, BaseException | None, bool]:
        """`(resposta, erro, cancelado)`: o POST numa thread, vigiando o cancelar.

        Um lote num modelo local leva minutos, e o "Cancelar" nao pode esperar
        por ele: a thread fica para tras (daemon) e a resposta, quando vier, e
        descartada.
        """
        caixa: dict[str, Any] = {}

        def enviar() -> None:
            try:
                caixa["resposta"] = self._http().post(
                    url, json=corpo, timeout=local_server.REQUEST_TIMEOUT, allow_redirects=False
                )
            except BaseException as exc:  # noqa: BLE001 - devolvido a quem chamou
                caixa["erro"] = exc

        fio = threading.Thread(target=enviar, daemon=True)
        fio.start()
        while fio.is_alive():
            fio.join(0.2)
            if cancel_flag is not None and cancel_flag.is_set() and fio.is_alive():
                return None, None, True
        return caixa.get("resposta"), caixa.get("erro"), False

    def _call_local_server(
        self, mensagem: str, log_message: LogMessage | None, cancel_flag: CancelFlag | None
    ) -> tuple[str | None, str]:
        """O lote pelo servidor local do programa de janela (ver `local_server`).

        Como na linha de comando, uma resposta sem o JSON do lote, ou que
        estourou o prazo, e tratada como CORTADA: o lote e dividido ao meio e
        tentado de novo (B1) — o que um modelo pequeno precisa.
        """
        url = f"{self.server_url}/chat/completions"
        tentativa = 0
        while True:
            tentativa += 1
            if _cancelled(cancel_flag):
                return None, REASON_ERROR
            com_esquema = self._server_schema
            self.usage.requests += 1
            resposta, erro, cancelado = self._post_cancelable(url, self._server_body(mensagem), cancel_flag)
            if cancelado:
                return None, REASON_ERROR
            if resposta is None:
                final = self._server_unreachable(erro, tentativa, log_message)
            else:
                final = self._server_outcome(resposta, tentativa, log_message)
            if final is not None:
                return final
            if com_esquema and not self._server_schema:
                tentativa -= 1  # a recusa do formato nao gasta uma tentativa

    def _server_body(self, mensagem: str) -> dict[str, Any]:
        corpo: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "\n\n".join(self.system_blocks)},
                {"role": "user", "content": mensagem},
            ],
            # Traducao nao e criacao: pouca variacao, menos invencao.
            "temperature": 0.2,
            "stream": False,
        }
        if self._server_schema:
            corpo["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "lote", "strict": True, "schema": ESQUEMA_DO_LOTE},
            }
        return corpo

    def _server_unreachable(
        self, erro: BaseException | None, tentativa: int, log_message: LogMessage | None
    ) -> tuple[str | None, str] | None:
        """O pedido que nao teve resposta: `None` para tentar de novo, ou o fim do lote."""
        if isinstance(erro, requests.Timeout):
            self._failure(
                f"o servidor local não respondeu em {local_server.REQUEST_TIMEOUT} s", log_message
            )
            return None, REASON_CUT
        if tentativa < MAX_ATTEMPTS:
            time.sleep(retry_delay_seconds(tentativa))
            return None
        self._failure(local_server._not_running(self.server_url), log_message)
        return None, REASON_ERROR

    def _server_outcome(
        self, resposta: requests.Response, tentativa: int, log_message: LogMessage | None
    ) -> tuple[str | None, str] | None:
        """O que a resposta decide: `None` para tentar de novo, ou o fim do lote."""
        status = resposta.status_code
        if status == 200:
            return self._read_server_answer(resposta, log_message)
        if status == 400 and self._server_schema:
            self._drop_server_schema(log_message)
            return None
        if status == 404:
            self._fatal(
                f"o servidor em {self.server_url} não tem o modelo '{self.model}'", log_message
            )
            return None, REASON_ERROR
        if status in RETRYABLE_STATUS and tentativa < MAX_ATTEMPTS:
            time.sleep(retry_delay_seconds(tentativa, status))
            return None
        detalhe = local_cli.error_tail(getattr(resposta, "text", "") or "")
        self._failure(
            f"o servidor local respondeu HTTP {status}" + (f": {detalhe}" if detalhe else ""),
            log_message,
        )
        return None, REASON_ERROR

    def _drop_server_schema(self, log_message: LogMessage | None) -> None:
        """Servidor que nao conhece `json_schema`: o resto da execucao vai sem
        o formato, e o JSON e garimpado da resposta."""
        self._server_schema = False
        if log_message:
            log_message(
                "  - IA local: o servidor recusou o formato JSON do lote (HTTP 400); "
                "seguindo sem ele."
            )

    def _read_server_answer(
        self, resposta: requests.Response, log_message: LogMessage | None
    ) -> tuple[str | None, str]:
        conteudo, motivo = self._parse_chat_completion(resposta, log_message)
        if conteudo is None:
            return None, motivo
        json_do_lote = local_cli.extract_batch_json(conteudo)
        if json_do_lote is None:
            self._failure(
                "a IA local não devolveu o JSON do lote: "
                + (local_cli.error_tail(conteudo) or "resposta vazia"),
                log_message,
            )
            return None, REASON_CUT
        return json_do_lote, REASON_OK

    # ------------------------------------------------------------- anthropic

    def _anthropic_client(self) -> Any:
        if self._client is None:
            import anthropic

            # O SDK ja tenta de novo 429 e 5xx (duas vezes, com espera crescente).
            self._client = anthropic.Anthropic(
                api_key=self.api_key, timeout=REQUEST_TIMEOUT, base_url=self.spec.base_url,
                http_client=anthropic.DefaultHttpxClient(follow_redirects=False),
            )
        return self._client

    def _call_anthropic(
        self, mensagem: str, log_message: LogMessage | None
    ) -> tuple[str | None, str]:
        import anthropic

        sistema = [
            {"type": "text", "text": bloco, "cache_control": {"type": "ephemeral"}}
            for bloco in self.system_blocks
        ]
        self.usage.requests += 1
        try:
            resposta = self._anthropic_client().messages.create(
                model=self.model,
                max_tokens=MAX_OUTPUT_TOKENS,
                system=sistema,
                messages=[{"role": "user", "content": mensagem}],
                output_config={"format": {"type": "json_schema", "schema": ESQUEMA_DO_LOTE}},
            )
        except (anthropic.APIStatusError, anthropic.APIConnectionError) as exc:
            self._anthropic_failure(exc, log_message)
            return None, REASON_ERROR
        self._count_anthropic_usage(resposta)
        return self._read_anthropic_answer(resposta, log_message)

    def _anthropic_failure(self, exc: Exception, log_message: LogMessage | None) -> None:
        """Conta da Anthropic (chave, permissao, modelo) e fatal; o resto e falha do lote."""
        import anthropic

        if isinstance(exc, anthropic.AuthenticationError):
            self._fatal(f"chave recusada pela Anthropic ({exc.status_code})", log_message)
        elif isinstance(exc, anthropic.PermissionDeniedError):
            self._fatal(f"chave sem permissao na Anthropic ({exc.status_code})", log_message)
        elif isinstance(exc, anthropic.NotFoundError):
            self._fatal(f"modelo '{self.model}' nao existe na Anthropic", log_message)
        elif isinstance(exc, anthropic.RateLimitError):
            self._failure("limite de requisicoes da Anthropic (429) esgotou as tentativas", log_message)
        elif isinstance(exc, anthropic.APIStatusError):
            self._failure(f"erro {exc.status_code} da Anthropic", log_message)
        else:
            self._failure("sem conexao com a Anthropic", log_message)

    def _count_anthropic_usage(self, resposta: Any) -> None:
        uso = getattr(resposta, "usage", None)
        if uso is None:
            return
        self.usage.input_tokens += getattr(uso, "input_tokens", 0) or 0
        self.usage.output_tokens += getattr(uso, "output_tokens", 0) or 0
        self.usage.cache_read_tokens += getattr(uso, "cache_read_input_tokens", 0) or 0
        self.usage.cache_write_tokens += getattr(uso, "cache_creation_input_tokens", 0) or 0

    def _read_anthropic_answer(self, resposta: Any, log_message: LogMessage | None) -> tuple[str | None, str]:
        if getattr(resposta, "stop_reason", None) == "refusal":
            self._failure("a Anthropic recusou o lote (refusal)", log_message)
            return None, REASON_REFUSAL
        if getattr(resposta, "stop_reason", None) == "max_tokens":
            self._failure("resposta cortada por max_tokens", log_message)
            return None, REASON_CUT
        for bloco in getattr(resposta, "content", []) or []:
            if getattr(bloco, "type", None) == "text":
                return str(bloco.text), REASON_OK
        self._failure("resposta sem texto", log_message)
        return None, REASON_ERROR

    # ------------------------------------------------------ chat/completions

    def _http(self) -> ChatClient:
        if self._client is None:
            self._client = requests.Session()
        return self._client

    def _call_chat_completions(
        self, mensagem: str, log_message: LogMessage | None, cancel_flag: CancelFlag | None
    ) -> tuple[str | None, str]:
        corpo: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "\n\n".join(self.system_blocks)},
                {"role": "user", "content": mensagem},
            ],
            "response_format": {"type": "json_object"},
            self.spec.max_tokens_field: MAX_OUTPUT_TOKENS,
        }
        cabecalhos = {"Authorization": f"Bearer {self.api_key}"}
        url = f"{self.spec.base_url}/chat/completions"
        for tentativa in range(1, MAX_ATTEMPTS + 1):
            if _cancelled(cancel_flag):
                return None, REASON_ERROR
            self.usage.requests += 1
            try:
                resposta = self._http().post(
                    url, json=corpo, headers=cabecalhos, timeout=REQUEST_TIMEOUT, allow_redirects=False
                )
            except requests.RequestException:
                if tentativa < MAX_ATTEMPTS:
                    time.sleep(retry_delay_seconds(tentativa))
                    continue
                self._failure(f"sem conexao com {self.spec.label}", log_message)
                return None, REASON_ERROR
            # 401, 403 e 404 nao estao em RETRYABLE_STATUS: decidem na primeira.
            status = resposta.status_code
            if status not in RETRYABLE_STATUS or tentativa == MAX_ATTEMPTS:
                return self._chat_outcome(resposta, log_message)
            time.sleep(retry_delay_seconds(tentativa, status))
        return None, REASON_ERROR

    def _chat_outcome(
        self, resposta: requests.Response, log_message: LogMessage | None
    ) -> tuple[str | None, str]:
        status = resposta.status_code
        if status in (401, 403):
            self._fatal(f"chave recusada por {self.spec.label} ({status})", log_message)
            return None, REASON_ERROR
        if status == 404:
            self._fatal(f"modelo '{self.model}' nao existe em {self.spec.label}", log_message)
            return None, REASON_ERROR
        if status != 200:
            self._failure(
                f"erro {status} de {self.spec.label}", log_message
            )
            return None, REASON_ERROR
        return self._parse_chat_completion(resposta, log_message)

    def _parse_chat_completion(
        self, resposta: requests.Response, log_message: LogMessage | None
    ) -> tuple[str | None, str]:
        try:
            dados = resposta.json()
        except ValueError:
            self._failure(f"resposta de {self.spec.label} nao e JSON", log_message)
            return None, REASON_ERROR
        self._count_chat_usage(dados)
        try:
            escolha = dados["choices"][0]
            mensagem = escolha["message"]
            conteudo = mensagem["content"]
        except (KeyError, IndexError, TypeError):
            self._failure(f"resposta de {self.spec.label} sem 'choices'", log_message)
            return None, REASON_ERROR
        if escolha.get("finish_reason") == "length":
            self._failure("resposta cortada pelo limite de saida", log_message)
            return None, REASON_CUT
        if isinstance(mensagem, dict) and mensagem.get("refusal"):
            self._failure(f"{self.spec.label} recusou o lote (refusal)", log_message)
            return None, REASON_REFUSAL
        if not isinstance(conteudo, str):
            conteudo = json.dumps(conteudo)
        return conteudo, REASON_OK

    def _count_chat_usage(self, dados: Any) -> None:
        uso = dados.get("usage") or {}
        detalhes = uso.get("prompt_tokens_details") or {}
        em_cache = int(detalhes.get("cached_tokens") or uso.get("prompt_cache_hit_tokens") or 0)
        # `prompt_tokens` INCLUI o que veio do cache; `Usage.input_tokens` e
        # so o que foi cobrado inteiro (ver o docstring de `Usage`).
        self.usage.input_tokens += max(0, int(uso.get("prompt_tokens") or 0) - em_cache)
        self.usage.cache_read_tokens += em_cache
        self.usage.output_tokens += int(uso.get("completion_tokens") or 0)

    # ---------------------------------------------------------------- erros

    def _failure(self, motivo: str, log_message: LogMessage | None) -> None:
        self.usage.failures += 1
        if log_message:
            log_message(f"  - Falha na API: {motivo}")

    def _fatal(self, motivo: str, log_message: LogMessage | None) -> None:
        self.usage.failures += 1
        self.fatal_error = motivo
        if log_message:
            log_message(f"[ERRO] {motivo}. Nenhuma outra requisicao sera feita nesta execucao.")


# ----------------------------------------------------------- conferencia

CHECK_TIMEOUT = 15


def check_credentials(
    provider_id: str,
    model: str,
    api_key: str | None = None,
    session: ChatClient | None = None,
    client: Any = None,
    command: str | None = None,
    server_url: str | None = None,
) -> tuple[bool, str]:
    """`(ok, texto)`: a chave e o nome do modelo, conferidos por uma requisicao
    GRATUITA — a API de modelos do provedor, que nao gera tokens.

    E o botao "Testar chaves e modelos" da tela de Configuracoes. Sem isto, um
    nome de modelo que o provedor aposentou ou uma chave colada errada so
    apareciam no meio de uma execucao, depois do dialogo de custo, como um 404
    ou 401 fatal. A Anthropic tem `GET /v1/models/{id}` (pelo SDK); a OpenAI
    tem `GET /models/{id}`; a DeepSeek documenta so a lista (`GET /models`),
    entao um 404 no id cai na lista e o nome e procurado nela. O texto vai
    para a tela (com acentos), nunca a chave (K1). `session`/`client` sao
    para os testes.
    """
    spec = PROVIDERS.get(provider_id)
    if spec is None:
        return False, f"provedor desconhecido: {provider_id!r}"
    if spec.is_local:
        return _check_local_engine(spec, model, command, server_url, session)
    chave = api_key or load_api_key(spec.id, spec.env_var)
    if not chave:
        return False, "sem chave para testar"
    modelo = (model or "").strip() or spec.default_model
    if spec.kind == "anthropic":
        return _check_anthropic(spec, modelo, chave, client)
    # `Any`: o `requests.Session` satisfaz o `ChatClient` na pratica, e o mypy
    # nao casa as assinaturas dos stubs com o Protocol.
    http: Any = session if session is not None else requests.Session()
    return _check_chat_completions(spec, modelo, chave, http)


def _check_local_engine(
    spec: ProviderSpec, model: str, command: str | None, server_url: str | None, session: Any
) -> tuple[bool, str]:
    if spec.kind == "cli":
        return local_cli.check_command(_local_cli_command(command), model)
    return local_server.check_server(_local_server_url(server_url), model, session)


def _check_anthropic(spec: ProviderSpec, modelo: str, chave: str, client: Any) -> tuple[bool, str]:
    if not anthropic_sdk_available():
        return False, "o pacote anthropic não está instalado (uv sync --extra llm)"
    import anthropic

    if client is None:
        client = anthropic.Anthropic(
            api_key=chave, timeout=CHECK_TIMEOUT, base_url=spec.base_url,
            http_client=anthropic.DefaultHttpxClient(follow_redirects=False),
        )
    try:
        resposta = client.models.retrieve(modelo)
    except (anthropic.APIStatusError, anthropic.APIConnectionError) as exc:
        return False, _anthropic_check_error(exc, modelo)
    nome = getattr(resposta, "display_name", "") or ""
    detalhe = f" ({nome})" if nome and nome != modelo else ""
    return True, f"chave aceita; modelo {modelo}{detalhe} existe"


def _anthropic_check_error(exc: Exception, modelo: str) -> str:
    import anthropic

    if isinstance(exc, anthropic.AuthenticationError):
        return "chave recusada (401)"
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "chave sem permissão (403)"
    if isinstance(exc, anthropic.NotFoundError):
        return f"modelo '{modelo}' não existe"
    if isinstance(exc, anthropic.APIStatusError):
        return f"erro {exc.status_code} da Anthropic"
    return "sem conexão com a Anthropic"


def _check_chat_completions(
    spec: ProviderSpec, modelo: str, chave: str, session: ChatClient
) -> tuple[bool, str]:
    cabecalhos = {"Authorization": f"Bearer {chave}"}
    try:
        resposta = session.get(f"{spec.base_url}/models/{modelo}", headers=cabecalhos, timeout=CHECK_TIMEOUT, allow_redirects=False)
    except requests.RequestException:
        return False, "sem conexão com o provedor"
    status = resposta.status_code
    if status == 200:
        return True, f"chave aceita; modelo {modelo} existe"
    if status in (401, 403):
        return False, f"chave recusada ({status})"
    if status != 404:
        return False, f"erro {status} do provedor"
    # 404: o modelo nao existe — ou o provedor nao tem o endpoint do id (a
    # DeepSeek documenta so a lista). A lista decide.
    return _model_in_list(modelo, _listed_models(spec, cabecalhos, session))


def _listed_models(spec: ProviderSpec, cabecalhos: dict[str, str], session: ChatClient) -> list[str]:
    """Os ids de `GET /models`; vazia se a lista nao veio ou nao se le."""
    try:
        lista = session.get(f"{spec.base_url}/models", headers=cabecalhos, timeout=CHECK_TIMEOUT, allow_redirects=False)
        return [str(item.get("id", "")) for item in (lista.json().get("data") or [])] if lista.status_code == 200 else []
    except (requests.RequestException, ValueError, AttributeError):
        return []


def _model_in_list(modelo: str, ids: list[str]) -> tuple[bool, str]:
    if modelo in ids:
        return True, f"chave aceita; modelo {modelo} existe"
    if ids:
        mostrados = ", ".join(ids[:8]) + (", …" if len(ids) > 8 else "")
        return False, f"modelo '{modelo}' não está na lista do provedor ({mostrados})"
    return False, f"modelo '{modelo}' não encontrado (404)"


def build_translator(
    provider_id: str,
    model: str,
    source_language: str,
    target_language: str,
    automatic_rules: list[Any] | None = None,
    suggestion_rules: list[Any] | None = None,
    api_key: str | None = None,
    command: str | None = None,
    server_url: str | None = None,
    session: Any = None,
) -> LLMTranslator:
    """O provedor pronto, ou `ValueError`/`LookupError` dizendo o que falta.

    `api_key` e `command` explicitos sao para os testes; sem eles, a chave vem
    do ambiente ou do arquivo (`api_keys`) e o comando da IA local, das
    configuracoes.
    """
    spec = PROVIDERS.get(provider_id)
    if spec is None:
        raise ValueError(f"provedor desconhecido: {provider_id!r}")
    if spec.kind == "cli":
        return _build_cli_translator(
            spec, model, source_language, target_language, automatic_rules, suggestion_rules, command
        )
    if spec.kind == "local_http":
        return _build_server_translator(
            spec, model, source_language, target_language, automatic_rules, suggestion_rules,
            server_url, session,
        )
    chave = api_key or load_api_key(spec.id, spec.env_var)
    if not chave:
        raise LookupError(f"sem chave de API para {spec.label}")
    if spec.kind == "anthropic" and not anthropic_sdk_available():
        raise ImportError("o pacote 'anthropic' nao esta instalado (uv sync --extra llm)")
    return LLMTranslator(
        spec, model, chave, source_language, target_language, automatic_rules, suggestion_rules
    )


def _build_server_translator(
    spec: ProviderSpec,
    model: str,
    source_language: str,
    target_language: str,
    automatic_rules: list[Any] | None,
    suggestion_rules: list[Any] | None,
    server_url: str | None,
    session: Any,
) -> LLMTranslator:
    try:
        base = local_server.normalize_url(_local_server_url(server_url))
    except local_server.ServerError as exc:
        raise LookupError(f"IA local: {exc}") from exc
    modelo = (model or "").strip()
    if not modelo:
        raise LookupError("IA local: escolha o modelo em Configurações")
    # Confere ANTES de iniciar: com o servidor desligado, cada lote
    # falharia sozinho ate o disjuntor parar a execucao.
    try:
        disponiveis = local_server.list_models(base, session)
    except local_server.ServerError as exc:
        raise LookupError(f"IA local: {exc}") from exc
    if disponiveis and modelo not in disponiveis:
        raise LookupError(f"IA local: o servidor em {base} não tem o modelo '{modelo}'")
    tradutor = LLMTranslator(
        spec, modelo, "", source_language, target_language,
        automatic_rules, suggestion_rules, server_url=base,
    )
    if session is not None:
        tradutor._client = session
    return tradutor


def _build_cli_translator(
    spec: ProviderSpec,
    model: str,
    source_language: str,
    target_language: str,
    automatic_rules: list[Any] | None,
    suggestion_rules: list[Any] | None,
    command: str | None,
) -> LLMTranslator:
    comando = _local_cli_command(command)
    try:
        argv = local_cli.split_command(comando, model)
    except local_cli.CommandError as exc:
        raise LookupError(f"IA local: {exc}") from exc
    if local_cli.resolve_executable(argv) is None:
        raise LookupError(f"IA local: programa '{argv[0]}' não encontrado no PATH")
    return LLMTranslator(
        spec, model, "", source_language, target_language,
        automatic_rules, suggestion_rules, command=comando,
    )
