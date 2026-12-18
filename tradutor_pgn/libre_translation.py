"""Cliente HTTP de uma instância LibreTranslate escolhida pelo usuário."""
from urllib.parse import urlsplit

import requests

DEFAULT_URL = "http://127.0.0.1:5000"


def validate_url(url):
    if not isinstance(url, str):
        raise ValueError("Informe uma URL HTTP(S) válida.")
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("Informe uma URL HTTP(S) válida, sem credenciais, consulta ou fragmento.")
    return url.strip().rstrip("/")


def _network_error(exc):
    if isinstance(exc, requests.exceptions.SSLError):
        return "Falha no certificado TLS do LibreTranslate. Confira o certificado do servidor."
    if isinstance(exc, requests.Timeout):
        return "O LibreTranslate excedeu o tempo de resposta. Confira se o servidor está ocupado."
    if isinstance(exc, requests.ConnectionError):
        return "Não foi possível estabelecer conexão com o LibreTranslate. Confira o endereço e se o servidor está em execução."
    return "Não foi possível comunicar com o LibreTranslate. Confira a rede e o servidor."


def _http_error(status):
    if status in (401, 403):
        return f"LibreTranslate respondeu HTTP {status}: acesso recusado; confira a chave e as permissões."
    if status == 429:
        return "LibreTranslate respondeu HTTP 429: limite de requisições atingido; aguarde e confira a cota do servidor."
    return f"LibreTranslate respondeu HTTP {status}; confira a instância, os idiomas e a chave."


def check_instance(url, source, target, *, get=None):
    """Consulta apenas os idiomas da instância; não envia textos ou chaves."""
    try:
        endpoint = validate_url(url) + "/languages"
    except (ValueError, TypeError):
        return False, "Endereço LibreTranslate inválido."
    languages, error = _fetch_languages(endpoint, get)
    if error is not None:
        return False, error
    if not _valid_languages(languages):
        return False, "O servidor devolveu uma lista de idiomas inválida."
    if not _offers_pair(languages, source, target):
        return False, "O servidor não oferece o par de idiomas selecionado. Instale os modelos correspondentes."
    return True, f"Conexão disponível; idioma de origem {source or 'automático'} e destino {target} disponíveis."


def _fetch_languages(endpoint, get):
    """`(idiomas, None)` com a resposta da instância, ou `(None, mensagem)`."""
    try:
        response = (get or requests.get)(endpoint, timeout=(5, 10), allow_redirects=False)
        try:
            if response.status_code != 200:
                return None, _http_error(response.status_code)
            return response.json(), None
        finally:
            response.close()
    except requests.RequestException as exc:
        return None, _network_error(exc)
    except (ValueError, AttributeError):
        return None, "O servidor devolveu uma lista de idiomas inválida."


def _valid_language(item):
    return (
        isinstance(item, dict) and isinstance(item.get("code"), str)
        and isinstance(item.get("targets"), list)
        and all(isinstance(code, str) for code in item["targets"])
    )


def _valid_languages(languages):
    return isinstance(languages, list) and bool(languages) and all(_valid_language(item) for item in languages)


def _offers_pair(languages, source, target):
    available = [item for item in languages if not source or source == "auto" or item["code"] == source]
    return bool(target) and any(target in item["targets"] for item in available)


def _cancelled(cancel_flag):
    return cancel_flag is not None and cancel_flag.is_set()


def _complete_batch(result, texts):
    """Uma traducao nao vazia para cada texto enviado."""
    return (
        isinstance(result, list) and len(result) == len(texts)
        and all(isinstance(item, str) and item.strip() for item in result)
    )


class LibreTranslator:
    run_label = "libretranslate"

    def __init__(self, url, api_key, source, target, *, post=None):
        self.url = validate_url(url)
        self.api_key = api_key
        self.source = source or "auto"
        self.target = target
        self.post = post or requests.post

    def describe(self):
        return "Motor LibreTranslate configurado."

    def translate_batch(self, texts, target, log_message, cancel_flag, contexts=None):
        if _cancelled(cancel_flag):
            return None
        answered, result = self._request(self._payload(texts), log_message)
        if not answered:
            return None
        if _cancelled(cancel_flag):
            return None
        if not _complete_batch(result, texts):
            log_message("[ERRO] LibreTranslate devolveu um lote incompleto ou inválido.")
            return None
        return result

    def _payload(self, texts):
        payload = {"q": texts, "source": self.source, "target": self.target, "format": "text"}
        if self.api_key:
            payload["api_key"] = self.api_key
        return payload

    def _request(self, payload, log_message):
        """`(True, translatedText)`, ou `(False, None)` com o erro ja registrado."""
        try:
            response = self.post(self.url + "/translate", json=payload, timeout=(10, 120), allow_redirects=False)
            try:
                if response.status_code != 200:
                    log_message("[ERRO] " + _http_error(response.status_code))
                    return False, None
                return True, response.json().get("translatedText")
            finally:
                response.close()
        except requests.RequestException as exc:
            log_message("[ERRO] " + _network_error(exc))
            return False, None
        except (ValueError, AttributeError):
            log_message("[ERRO] Não foi possível obter resposta válida do LibreTranslate. Confira se a instância está em execução.")
            return False, None
