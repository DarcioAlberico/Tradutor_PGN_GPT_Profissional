"""Google Cloud Translation oficial (RG-001), com a chave de API do usuário.

O motor `google` do programa chama um endpoint público e não documentado
(`client=gtx`); este adaptador usa a API oficial e cobrada do Google Cloud,
com contrato, cota e termos da conta do próprio usuário.

**Por que a edição Basic (v2), e não a Advanced (v3).** O preço por caractere
é o mesmo nas duas para tradução de texto. A v3 só aceita credenciais OAuth 2
(conta de serviço): exigiria o pacote `google-auth` no executável e guardar a
chave privada de uma conta de serviço — um segredo maior e mais difícil de
revogar que uma chave de API restrita à Cloud Translation API. A v2 aceita a
chave de API, que fica protegida como as demais (`api_keys`, DPAPI/chaveiro) e
viaja no cabeçalho `x-goog-api-key`, nunca na URL (que vai para logs de proxy).
Glossários e modelos personalizados da v3 não são usados pelo programa.

O adaptador tem a mesma forma do `LibreTranslator`: `translate_batch` recebe
uma lista estruturada de textos (sem o separador `|||`, RG-028) e devolve uma
lista do mesmo tamanho, ou `None` quando o lote falhou. Respostas de erro não
são registradas com o corpo, que pode ecoar o texto enviado.
"""

from __future__ import annotations

import requests

from .translation_api import (
    RETRYABLE_STATUS,
    parse_retry_after,
    retry_delay_seconds,
    wait_for_server_delay,
)

ENDPOINT = "https://translation.googleapis.com/language/translate/v2"
POLICY_URL = "https://cloud.google.com/translate/data-usage"
ENV_VAR = "GOOGLE_TRANSLATE_API_KEY"
KEY_ID = "google-cloud"
# Limites recomendados da edição Basic: até 128 textos por requisição e
# requisições pequenas (a documentação recomenda até ~5 mil caracteres).
MAX_SEGMENTS = 128
MAX_REQUEST_CHARS = 5000
# US$ 20 por milhão de caracteres (Basic e Advanced, tabela pública de
# 2026-12); os primeiros 500 mil caracteres do mês são gratuitos por conta de
# faturamento. A estimativa do log é só indicativa: a fatura é do Google.
USD_PER_MILLION_CHARS = 20.0
# Novas tentativas de um grupo em 429/5xx e erro de rede: o mesmo recuo
# exponencial do gtx, mas um `Retry-After` do servidor manda. Uma espera pedida
# acima de `MAX_SERVER_WAIT_SECONDS` desiste do lote em vez de bloquear.
MAX_ATTEMPTS = 4
MAX_SERVER_WAIT_SECONDS = 300.0


def _network_error(exc):
    if isinstance(exc, requests.exceptions.SSLError):
        return "Falha no certificado TLS ao contatar o Google Cloud Translation."
    if isinstance(exc, requests.Timeout):
        return "O Google Cloud Translation excedeu o tempo de resposta."
    if isinstance(exc, requests.ConnectionError):
        return "Não foi possível conectar ao Google Cloud Translation. Confira a rede."
    return "Não foi possível comunicar com o Google Cloud Translation."


def _http_error(status):
    if status == 400:
        return ("Google Cloud Translation respondeu HTTP 400: chave inválida ou "
                "pedido recusado; confira a chave e os idiomas.")
    if status in (401, 403):
        return (f"Google Cloud Translation respondeu HTTP {status}: acesso recusado; "
                "confira se a Cloud Translation API está ativada no projeto, se o "
                "faturamento está ligado e se a chave pode usá-la.")
    if status == 429:
        return ("Google Cloud Translation respondeu HTTP 429: cota do projeto "
                "atingida; aguarde ou ajuste a cota no console do Google Cloud.")
    return f"Google Cloud Translation respondeu HTTP {status}."


def _headers(api_key):
    return {"x-goog-api-key": api_key}


def estimate_cost_usd(texts) -> float:
    """O custo indicativo de enviar `texts`, sem descontar a cota gratuita."""
    caracteres = sum(len(texto) for texto in texts)
    return caracteres * USD_PER_MILLION_CHARS / 1_000_000


def check_credentials(api_key, source, target, *, get=None):
    """Consulta só a lista de idiomas (gratuita): não envia comentários.

    Devolve `(ok, mensagem)`. Confirma que a chave é aceita pela Cloud
    Translation API e que o par selecionado existe; não garante que haverá
    cota para uma tradução posterior."""
    if not api_key:
        return False, "Sem chave do Google Cloud Translation."
    try:
        response = (get or requests.get)(
            ENDPOINT + "/languages", params={"target": "en"},
            headers=_headers(api_key), timeout=(5, 15), allow_redirects=False,
        )
        try:
            if response.status_code != 200:
                return False, _http_error(response.status_code)
            dados = response.json()
        finally:
            response.close()
    except requests.RequestException as exc:
        return False, _network_error(exc)
    except (ValueError, AttributeError):
        return False, "O Google Cloud Translation devolveu uma resposta inválida."
    try:
        codigos = {item["language"].lower() for item in dados["data"]["languages"]}
    except (KeyError, TypeError, AttributeError):
        return False, "O Google Cloud Translation devolveu uma lista de idiomas inválida."

    def presente(codigo):
        codigo = (codigo or "").lower()
        return codigo in codigos or codigo.split("-")[0] in {c.split("-")[0] for c in codigos}

    if source and source != "auto" and not presente(source):
        return False, f"O idioma de origem {source} não é oferecido pelo Google Cloud Translation."
    if not target or not presente(target):
        return False, f"O idioma de destino {target or '?'} não é oferecido pelo Google Cloud Translation."
    return True, "Chave aceita; o par de idiomas selecionado está disponível."


def _groups(texts):
    """Índices em grupos de até `MAX_SEGMENTS` textos e ~`MAX_REQUEST_CHARS`
    caracteres; um texto maior que o limite vai sozinho."""
    grupo, tamanho = [], 0
    for indice, texto in enumerate(texts):
        if grupo and (len(grupo) >= MAX_SEGMENTS or tamanho + len(texto) > MAX_REQUEST_CHARS):
            yield grupo
            grupo, tamanho = [], 0
        grupo.append(indice)
        tamanho += len(texto)
    if grupo:
        yield grupo


class GoogleCloudTranslator:
    run_label = "google-cloud"

    def __init__(self, api_key, source, target, *, post=None, wait=None):
        if not api_key:
            raise ValueError("Sem chave do Google Cloud Translation")
        self.api_key = api_key
        self.source = source if source and source != "auto" else None
        self.target = target
        self.post = post or requests.post
        self.characters_sent = 0
        self.requests_made = 0
        self.wait = wait or wait_for_server_delay

    def describe(self):
        return "Motor Google Cloud Translation (oficial, edição Basic) configurado."

    def translate_batch(self, texts, target, log_message, cancel_flag, contexts=None):
        resultado = [None] * len(texts)
        for grupo in _groups(texts):
            if cancel_flag is not None and cancel_flag.is_set():
                return None
            parte = [texts[i] for i in grupo]
            payload = {"q": parte, "target": self.target or target, "format": "text"}
            if self.source:
                payload["source"] = self.source
            traducoes = self._send_group(payload, parte, log_message, cancel_flag)
            if traducoes is None:
                return None
            if not isinstance(traducoes, list) or len(traducoes) != len(parte):
                log_message("[ERRO] O Google Cloud Translation devolveu um lote incompleto.")
                return None
            for indice, item in zip(grupo, traducoes):
                texto = item.get("translatedText") if isinstance(item, dict) else None
                if not isinstance(texto, str) or not texto.strip():
                    log_message("[ERRO] O Google Cloud Translation devolveu uma tradução vazia.")
                    return None
                # `format=text`: a resposta vem sem entidades HTML, e o texto
                # é gravado como veio (desfazer `&amp;` mudaria um original
                # que contenha essa sequência literalmente).
                resultado[indice] = texto
        if cancel_flag is not None and cancel_flag.is_set():
            return None
        return resultado

    def _send_group(self, payload, parte, log_message, cancel_flag):
        """Uma requisição com novas tentativas; a lista `translations` ou `None`."""
        for tentativa in range(1, MAX_ATTEMPTS + 1):
            if cancel_flag is not None and cancel_flag.is_set():
                return None
            status = None
            retry_after = None
            try:
                self.requests_made += 1
                self.characters_sent += sum(len(t) for t in parte)
                response = self.post(
                    ENDPOINT, json=payload, headers=_headers(self.api_key),
                    timeout=(10, 120), allow_redirects=False,
                )
                try:
                    status = response.status_code
                    if status == 200:
                        return response.json()["data"]["translations"]
                    headers = getattr(response, "headers", None) or {}
                    retry_after = parse_retry_after(headers.get("Retry-After"))
                finally:
                    response.close()
            except requests.RequestException as exc:
                if tentativa == MAX_ATTEMPTS:
                    log_message("[ERRO] " + _network_error(exc))
                    return None
            except (ValueError, KeyError, TypeError, AttributeError):
                log_message("[ERRO] O Google Cloud Translation devolveu uma resposta inválida.")
                return None
            if status is not None and (status not in RETRYABLE_STATUS or tentativa == MAX_ATTEMPTS):
                log_message("[ERRO] " + _http_error(status))
                return None
            espera = retry_after if retry_after is not None else retry_delay_seconds(tentativa, status)
            if espera > MAX_SERVER_WAIT_SECONDS:
                log_message("[ERRO] " + _http_error(status or 503)
                            + f" O servidor pediu {espera:.0f} s de espera; lote interrompido.")
                return None
            log_message(f"[AVISO] Google Cloud Translation: nova tentativa em {espera:.1f} s.")
            if self.wait(espera, cancel_flag):
                return None
        return None

    def usage_summary(self):
        custo = self.characters_sent * USD_PER_MILLION_CHARS / 1_000_000
        return (f"Google Cloud Translation: {self.requests_made} requisição(ões), "
                f"{self.characters_sent} caracteres enviados; custo indicativo US$ {custo:.4f} "
                "(sem descontar a cota gratuita mensal).")
