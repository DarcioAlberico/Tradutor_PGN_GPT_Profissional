"""Adaptador do Google oferecido pela biblioteca deep-translator."""
import time
from types import FunctionType, SimpleNamespace

import requests
from deep_translator import GoogleTranslator
from deep_translator.exceptions import TooManyRequests

from .translation_api import (
    MAX_SERVER_WAIT_SECONDS,
    RequestPacer,
    parse_retry_after,
    split_text_for_translation,
    wait_for_server_delay,
)


class _ServerThrottle(Exception):
    def __init__(self, status, retry_after):
        self.status = status
        self.retry_after = retry_after


class _SharedWaitStopped(Exception):
    pass


def timed_google_translator(source, target):
    """Use the library parser with a request timeout local to this instance.

    deep-translator 1.11.4 does not expose a timeout. Rebind its method to
    an isolated globals dictionary so other threads and libraries are untouched.
    """
    client = GoogleTranslator(source=source, target=target)
    client._before_http = None
    client._metrics = None
    original = GoogleTranslator.translate
    namespace = dict(original.__globals__)
    def get(*args, **kwargs):
        if client._before_http is not None and not client._before_http():
            raise _SharedWaitStopped()
        if client._metrics is not None:
            client._metrics.record_attempt(len(kwargs.get("params", {}).get("q", "")))
        kwargs["allow_redirects"] = False
        response = requests.get(*args, timeout=30, **kwargs)
        if client._metrics is not None:
            client._metrics.record_status(response.status_code)
        if response.status_code in (403, 429, 503):
            try:
                headers = getattr(response, "headers", {})
                raise _ServerThrottle(response.status_code, headers.get("Retry-After"))
            finally:
                response.close()
        return response

    namespace["requests"] = SimpleNamespace(get=get)
    bounded = FunctionType(original.__code__, namespace, original.__name__,
                           original.__defaults__, original.__closure__)
    client.translate = bounded.__get__(client, type(client))
    return client


# Pausa minima no controle compartilhado por status; o resto so pausa se o
# servidor disser quanto.
_THROTTLE_MINIMUM_SECONDS = {403: 300.0, 429: 30.0}


def _cancelled(cancel_flag):
    return cancel_flag is not None and cancel_flag.is_set()


def _honor_server_wait(controls, cancel_flag):
    """Cumpre o Retry-After pendente em qualquer controle; False = desistir."""
    if any(control.retry_after_blocked for control in controls):
        return False
    remaining = max(0.0, max(control.retry_after_not_before for control in controls) - time.monotonic())
    if remaining and wait_for_server_delay(remaining, cancel_flag):
        return False
    for control in controls:
        control.retry_after_not_before = 0.0
    return True


def _share_throttle(status, delay, pacer, log_message):
    """Grava no controle compartilhado a pausa do servidor; False = desistir."""
    if pacer is None or (status not in (403, 429) and delay is None):
        return True
    minimum = _THROTTLE_MINIMUM_SECONDS.get(status, 0.0)
    if pacer.defer_shared(max(delay or 0.0, minimum), log_message):
        return True
    if status == 429:
        pacer.notify_rate_limited()
    return False


def _keep_server_wait(controls, delay):
    for control in controls:
        if delay > MAX_SERVER_WAIT_SECONDS:
            control.retry_after_blocked = True
        else:
            control.retry_after_not_before = time.monotonic() + delay


def _handle_throttle(exc, controls, pacer, log_message):
    if exc.status == 429 and pacer is not None:
        pacer.record_rate_limited()
    delay = parse_retry_after(exc.retry_after)
    if not _share_throttle(exc.status, delay, pacer, log_message):
        return
    if delay is not None:
        _keep_server_wait(controls, delay)
    if exc.status == 429 and pacer is not None:
        pacer.notify_rate_limited()
    if log_message:
        log_message(f"[ERRO deep-translator] Servidor temporariamente indisponível (HTTP {exc.status}).")


def _handle_library_limit(pacer, log_message):
    if pacer is not None:
        pacer.record_rate_limited()
        pacer.notify_rate_limited("library_limit")
    if log_message:
        log_message("[ERRO deep-translator] Limite de requisicoes atingido.")


class DeepTranslatorAdapter:
    """Uma instância por execução sequencial; não compartilhe entre threads.

    O cliente da biblioteca altera parâmetros internos a cada chamada. O
    controlador de ritmo também pertence ao mesmo worker e não coordena
    chamadas concorrentes nem processos diferentes.
    """

    def __init__(self, source_language, target_language):
        self.client = timed_google_translator(source_language or "auto", target_language)
        self._last_request_finished = None
        self._retry_control = RequestPacer()

    def translate(self, text, log_message=None, cancel_flag=None, pacer=None):
        result = []
        controls = (self._retry_control,) if pacer is None else (self._retry_control, pacer)
        for chunk in split_text_for_translation(text, max_chars=4999):
            if not self._ready_to_send(controls, pacer, cancel_flag):
                return None
            translated = self._send(chunk, controls, pacer, cancel_flag, log_message)
            if translated is None:
                return None
            result.append(translated)
        return " ".join(result)

    def _ready_to_send(self, controls, pacer, cancel_flag):
        if _cancelled(cancel_flag):
            return False
        if not _honor_server_wait(controls, cancel_flag):
            return False
        if not self._pace(pacer, cancel_flag):
            return False
        return not _cancelled(cancel_flag)

    def _pace(self, pacer, cancel_flag):
        """Intervalo do pacer desde o fim da requisicao anterior; False = cancelado."""
        if self._last_request_finished is None or pacer is None:
            return True
        elapsed = time.monotonic() - self._last_request_finished
        delay = max(0.0, pacer.next_delay() - elapsed)
        if not delay:
            return True
        if cancel_flag is not None and hasattr(cancel_flag, "wait"):
            return not cancel_flag.wait(delay)
        time.sleep(delay)
        return True

    def _arm_client(self, pacer, cancel_flag, log_message):
        self.client._before_http = (
            None if pacer is None else lambda: pacer.wait_shared(cancel_flag, log_message)
        )
        self.client._metrics = None if pacer is None else pacer.metrics

    def _send(self, chunk, controls, pacer, cancel_flag, log_message):
        """Uma requisicao; devolve o texto traduzido ou None."""
        self._arm_client(pacer, cancel_flag, log_message)
        try:
            translated = self.client.translate(chunk)
        except _SharedWaitStopped:
            return None
        except _ServerThrottle as exc:
            _handle_throttle(exc, controls, pacer, log_message)
            return None
        except TooManyRequests:
            _handle_library_limit(pacer, log_message)
            return None
        except Exception as exc:
            if log_message:
                log_message(f"[ERRO deep-translator] Falha na tradução ({type(exc).__name__}).")
            return None
        finally:
            self.client._before_http = None
            self.client._metrics = None
            self._last_request_finished = time.monotonic()
        if not isinstance(translated, str) or not translated.strip():
            return None
        if pacer is not None:
            pacer.record_success()
        return translated.strip()
