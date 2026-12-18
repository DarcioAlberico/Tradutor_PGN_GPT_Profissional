"""RG-001: o motor oficial Google Cloud Translation (edição Basic, v2)."""

from threading import Event
from types import SimpleNamespace

import pytest
import requests

from tradutor_pgn import google_cloud_translation as gct
from tradutor_pgn.google_cloud_translation import GoogleCloudTranslator


class Response:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code = status
        self.payload = payload
        self.headers = headers or {}

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload

    def close(self):
        pass


def echo_post(calls):
    def post(url, **kwargs):
        calls.append((url, kwargs))
        textos = kwargs["json"]["q"]
        return Response(payload={"data": {"translations": [{"translatedText": f"<{t}>"} for t in textos]}})
    return post


def test_the_batch_goes_as_a_list_and_the_key_only_in_the_header():
    calls = []
    client = GoogleCloudTranslator("AIza-segredo", "en", "pt", post=echo_post(calls))
    assert client.translate_batch(["Hello", "a ||| b"], "pt", lambda _: None, Event()) == ["<Hello>", "<a ||| b>"]
    url, kwargs = calls[0]
    assert url == gct.ENDPOINT
    assert "segredo" not in url
    assert kwargs["headers"] == {"x-goog-api-key": "AIza-segredo"}
    assert kwargs["json"] == {"q": ["Hello", "a ||| b"], "target": "pt", "format": "text", "source": "en"}
    assert kwargs["allow_redirects"] is False


def test_auto_source_is_not_sent():
    calls = []
    GoogleCloudTranslator("k", "auto", "pt", post=echo_post(calls)).translate_batch(["x"], "pt", print, None)
    assert "source" not in calls[0][1]["json"]


def test_large_batches_are_split_and_reassembled_in_order(monkeypatch):
    monkeypatch.setattr(gct, "MAX_SEGMENTS", 2)
    monkeypatch.setattr(gct, "MAX_REQUEST_CHARS", 10)
    calls = []
    client = GoogleCloudTranslator("k", "en", "pt", post=echo_post(calls))
    textos = ["a", "b", "c", "0123456789xyz", "d"]
    assert client.translate_batch(textos, "pt", print, None) == [f"<{t}>" for t in textos]
    assert [c[1]["json"]["q"] for c in calls] == [["a", "b"], ["c"], ["0123456789xyz"], ["d"]]
    assert client.characters_sent == sum(map(len, textos))
    assert client.requests_made == 4


@pytest.mark.parametrize("payload", [
    {"data": {"translations": [{"translatedText": "só um"}]}},
    {"data": {"translations": [{"translatedText": " "}, {"translatedText": "b"}]}},
    {"data": {}},
    ValueError("json"),
])
def test_invalid_responses_fail_the_whole_batch(payload):
    logs = []
    client = GoogleCloudTranslator("k", "en", "pt", post=lambda *a, **k: Response(payload=payload))
    assert client.translate_batch(["a", "b"], "pt", logs.append, None) is None
    assert logs and logs[0].startswith("[ERRO]")


@pytest.mark.parametrize("status,trecho", [(400, "chave"), (403, "ativada"), (429, "cota"), (500, "HTTP 500")])
def test_http_errors_are_explained_without_the_body(status, trecho):
    logs = []
    resposta = Response(status, payload={"error": {"message": "ecoa Hello"}})
    client = GoogleCloudTranslator("k-segredo", "en", "pt", post=lambda *a, **k: resposta,
                                   wait=lambda *_: False)
    assert client.translate_batch(["Hello"], "pt", logs.append, None) is None
    assert trecho in logs[-1]
    assert not any("Hello" in linha or "segredo" in linha for linha in logs)


def test_retryable_errors_wait_and_retry_honoring_retry_after():
    respostas = [Response(429, headers={"Retry-After": "7"}), Response(503),
                 Response(payload={"data": {"translations": [{"translatedText": "ok"}]}})]
    esperas = []
    client = GoogleCloudTranslator("k", "en", "pt", post=lambda *a, **k: respostas.pop(0),
                                   wait=lambda d, _c: esperas.append(d) or False)
    assert client.translate_batch(["a"], "pt", print, None) == ["ok"]
    assert esperas[0] == 7.0 and len(esperas) == 2
    assert client.requests_made == 3


def test_non_retryable_errors_and_huge_waits_give_up_at_once():
    for resposta in (Response(403), Response(429, headers={"Retry-After": "3600"})):
        chamadas = []
        client = GoogleCloudTranslator("k", "en", "pt", post=lambda *a, **k: chamadas.append(1) or resposta,
                                       wait=lambda *_: pytest.fail("esperou"))
        assert client.translate_batch(["a"], "pt", lambda _m: None, None) is None
        assert len(chamadas) == 1


def test_cancel_during_the_wait_stops_the_batch():
    client = GoogleCloudTranslator("k", "en", "pt", post=lambda *a, **k: Response(503),
                                   wait=lambda *_: True)
    assert client.translate_batch(["a"], "pt", lambda _m: None, None) is None
    assert client.requests_made == 1


def test_network_errors_are_reported_without_details():
    def post(*_a, **_k):
        raise requests.ConnectionError("https://x?key=segredo")
    logs = []
    client = GoogleCloudTranslator("k", "en", "pt", post=post, wait=lambda *_: False)
    assert client.translate_batch(["a"], "pt", logs.append, None) is None
    assert client.requests_made == gct.MAX_ATTEMPTS
    assert not any("segredo" in linha for linha in logs)


def test_cancel_prevents_the_network_call():
    cancel = Event()
    cancel.set()
    def post(*_a, **_k):
        raise AssertionError("chamou a rede")
    assert GoogleCloudTranslator("k", "en", "pt", post=post).translate_batch(["a"], "pt", print, cancel) is None


def test_no_key_refuses_to_build():
    with pytest.raises(ValueError):
        GoogleCloudTranslator(None, "en", "pt")


def languages(*codes):
    return Response(payload={"data": {"languages": [{"language": c} for c in codes]}})


def test_credentials_check_lists_languages_without_sending_comments():
    calls = []
    def get(url, **kwargs):
        calls.append((url, kwargs))
        return languages("en", "pt", "zh-CN")
    ok, msg = gct.check_credentials("k", "en", "pt", get=get)
    assert ok, msg
    assert calls[0][0].endswith("/languages")
    assert calls[0][1]["headers"] == {"x-goog-api-key": "k"}
    assert gct.check_credentials("k", "auto", "zh", get=lambda *a, **k: languages("zh-CN"))[0]
    ok, msg = gct.check_credentials("k", "en", "xx", get=get)
    assert not ok and "destino" in msg
    ok, msg = gct.check_credentials("k", "en", "pt", get=lambda *a, **k: Response(403))
    assert not ok and "403" in msg
    assert gct.check_credentials("", "en", "pt") == (False, "Sem chave do Google Cloud Translation.")


def test_cost_estimate_is_per_character():
    assert gct.estimate_cost_usd(["a" * 500_000, "b" * 500_000]) == pytest.approx(20.0)


def test_privacy_notice_names_endpoint_policy_and_billing():
    from tradutor_pgn.provider_privacy import notice_for
    notice = notice_for("google-cloud")
    assert notice.key == "privacy-v1:google-cloud"
    assert notice.endpoint == gct.ENDPOINT
    assert notice.policy_url == gct.POLICY_URL
    assert "cobrada" in notice.message and "sem contexto" in notice.message


def test_the_provider_is_configured_only_with_a_key(monkeypatch):
    from tradutor_pgn import llm_providers
    chaves = {}
    monkeypatch.setattr(llm_providers, "load_api_key", lambda pid, env=None: chaves.get(pid))
    assert "google-cloud" not in llm_providers.configured_providers()
    chaves["google-cloud"] = "k"
    assert llm_providers.configured_providers()[0] == "google-cloud"
    assert llm_providers.provider_label("google-cloud") == "Google Cloud Translation (oficial)"


def test_choosing_it_asks_for_consent_and_remembers_the_choice(monkeypatch):
    from tradutor_pgn import app_actions
    monkeypatch.setattr(app_actions, "configured_providers", lambda: ["google-cloud"])
    monkeypatch.setattr(app_actions, "load_settings", lambda: {})
    monkeypatch.setattr(app_actions, "ask_translation_provider", lambda *a: "google-cloud")
    monkeypatch.setattr(app_actions, "write_main_window_settings", lambda *a: None)
    avisos = []
    monkeypatch.setattr(app_actions, "confirm_provider_privacy", lambda _app, notice: avisos.append(notice) or True)
    app = SimpleNamespace(translation_provider="google")
    assert app_actions.choose_translation_provider(app) == "google-cloud"
    assert avisos[0].key == "privacy-v1:google-cloud"
    assert app.translation_provider == "google-cloud"


def test_without_a_key_the_choice_is_refused(monkeypatch):
    from tradutor_pgn import app_actions
    monkeypatch.setattr(app_actions, "configured_providers", lambda: [])
    monkeypatch.setattr(app_actions, "load_settings", lambda: {})
    monkeypatch.setattr(app_actions, "ask_translation_provider", lambda *a: "google-cloud")
    monkeypatch.setattr(app_actions, "confirm_provider_privacy", lambda *a: pytest.fail("pediu consentimento"))
    assert app_actions.choose_translation_provider(SimpleNamespace(translation_provider="google")) is None


def test_the_saved_choice_is_accepted_by_the_settings_file():
    from tradutor_pgn.settings import read_main_window_settings
    valores = read_main_window_settings({"main_window": {"translation_provider": "google-cloud"}}, {"pt": "Português"})
    assert valores["translation_provider"] == "google-cloud"


def test_worker_sends_structured_batches_and_never_falls_back(tmp_path, monkeypatch):
    from helpers import WorkerFallbackHarness
    from tradutor_pgn import translation_worker
    calls = []

    class Fake:
        run_label = "google-cloud"

        def __init__(self, key, source, target):
            assert key == "k"

        def describe(self):
            return "Google Cloud"

        def translate_batch(self, texts, target, log, cancel, contexts=None):
            calls.append(list(texts))
            return [f"<{t}>" for t in texts]

        def usage_summary(self):
            return "Google Cloud Translation: resumo"

    monkeypatch.setattr(translation_worker, "GoogleCloudTranslator", Fake)
    monkeypatch.setattr(translation_worker.api_keys, "load_api_key", lambda *a: "k")
    harness = WorkerFallbackHarness()

    def no_gtx(*_a, **_k):
        raise AssertionError("o gtx foi chamado")

    app, _ = harness.run_worker(tmp_path, no_gtx, provider="google-cloud")
    assert calls == [harness.COMMENTS]
    assert harness.stored(tmp_path / "cache.db") == {t: f"<{t}>" for t in harness.COMMENTS}
    assert any("Estimativa Google Cloud" in line for line in app.logs)
    assert any("Google Cloud Translation: resumo" in line for line in app.logs)
    assert not any("[ERRO GERAL]" in line for line in app.logs)


def test_worker_without_key_aborts_before_any_call(tmp_path, monkeypatch):
    from helpers import WorkerFallbackHarness
    from tradutor_pgn import translation_worker
    monkeypatch.setattr(translation_worker.api_keys, "load_api_key", lambda *a: None)
    harness = WorkerFallbackHarness()

    def no_gtx(*_a, **_k):
        raise AssertionError("o gtx foi chamado")

    app, _ = harness.run_worker(tmp_path, no_gtx, provider="google-cloud")
    assert any("Sem chave do Google Cloud" in line for line in app.logs)


def test_credentials_check_explains_each_failure():
    def raising(exc):
        def get(*_a, **_k):
            raise exc
        return get

    def answering(response):
        return lambda *_a, **_k: response

    casos = [
        (raising(requests.ConnectionError("https://x?key=segredo")),
         "Não foi possível conectar ao Google Cloud Translation. Confira a rede."),
        (raising(requests.Timeout()), "O Google Cloud Translation excedeu o tempo de resposta."),
        (answering(Response(payload=ValueError("json"))),
         "O Google Cloud Translation devolveu uma resposta inválida."),
        (answering(Response(payload=requests.JSONDecodeError("x", "doc", 0))),
         "O Google Cloud Translation devolveu uma resposta inválida."),
        (answering(Response(payload={"data": {}})),
         "O Google Cloud Translation devolveu uma lista de idiomas inválida."),
        (answering(Response(payload=None)),
         "O Google Cloud Translation devolveu uma lista de idiomas inválida."),
        (answering(languages("pt")),
         "O idioma de origem xx não é oferecido pelo Google Cloud Translation."),
    ]
    for get, mensagem in casos:
        assert gct.check_credentials("k", "xx", "pt", get=get) == (False, mensagem)
    assert gct.check_credentials("k", "en", "", get=answering(languages("en", "pt"))) == (
        False, "O idioma de destino ? não é oferecido pelo Google Cloud Translation.")
    assert gct.check_credentials("k", "EN-gb", "PT", get=answering(languages("en", "pt-BR"))) == (
        True, "Chave aceita; o par de idiomas selecionado está disponível.")


def test_retries_are_announced_and_the_last_status_is_explained(monkeypatch):
    monkeypatch.setattr(gct, "retry_delay_seconds", lambda tentativa, status: tentativa * 1.25)
    respostas = [Response(429, headers={"Retry-After": "7"}), Response(503), Response(502), Response(500)]
    logs = []
    esperas = []
    client = GoogleCloudTranslator("k", "en", "pt", post=lambda *a, **k: respostas.pop(0),
                                   wait=lambda d, c: esperas.append((d, c)) or False)
    cancel = Event()
    assert client.translate_batch(["a"], "pt", logs.append, cancel) is None
    assert logs == [
        "[AVISO] Google Cloud Translation: nova tentativa em 7.0 s.",
        "[AVISO] Google Cloud Translation: nova tentativa em 2.5 s.",
        "[AVISO] Google Cloud Translation: nova tentativa em 3.8 s.",
        "[ERRO] Google Cloud Translation respondeu HTTP 500.",
    ]
    assert esperas == [(7.0, cancel), (2.5, cancel), (3.75, cancel)]
    assert client.requests_made == 4


def test_a_huge_server_wait_names_the_wait_and_stops():
    logs = []
    client = GoogleCloudTranslator("k", "en", "pt", post=lambda *a, **k: Response(503, headers={"Retry-After": "3600"}),
                                   wait=lambda *_: pytest.fail("esperou"))
    assert client.translate_batch(["a"], "pt", logs.append, None) is None
    assert logs == ["[ERRO] Google Cloud Translation respondeu HTTP 503. "
                    "O servidor pediu 3600 s de espera; lote interrompido."]


def test_a_network_error_is_retried_then_the_batch_goes_through(monkeypatch):
    monkeypatch.setattr(gct, "retry_delay_seconds", lambda tentativa, status: 0.5 if status is None else 99)
    respostas = [requests.Timeout("segredo"), Response(payload={"data": {"translations": [{"translatedText": "ok"}]}})]

    def post(*_a, **_k):
        resposta = respostas.pop(0)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    logs = []
    client = GoogleCloudTranslator("k", "en", "pt", post=post, wait=lambda *_: False)
    assert client.translate_batch(["a"], "pt", logs.append, None) == ["ok"]
    assert logs == ["[AVISO] Google Cloud Translation: nova tentativa em 0.5 s."]
    assert client.requests_made == 2 and client.characters_sent == 2


def test_an_unreadable_200_from_the_library_is_not_retried():
    """`requests` levanta JSONDecodeError num 200 ilegivel. Ele e tambem uma
    RequestException, e por isso chegava ao log como "respondeu HTTP 200" —
    uma frase que diz que deu certo. O que houve foi uma resposta invalida."""
    chamadas = []

    def post(*_a, **_k):
        chamadas.append(1)
        return Response(payload=requests.JSONDecodeError("x", "doc", 0))

    logs = []
    client = GoogleCloudTranslator("k", "en", "pt", post=post, wait=lambda *_: pytest.fail("esperou"))
    assert client.translate_batch(["a"], "pt", logs.append, None) is None
    assert logs == ["[ERRO] O Google Cloud Translation devolveu uma resposta inválida."]
    assert len(chamadas) == 1


def test_null_translations_fail_the_batch_saying_why():
    """Antes o lote falhava sem uma linha no log: o usuario via comentarios
    sem traducao e nenhum motivo."""
    client = GoogleCloudTranslator("k", "en", "pt", post=lambda *a, **k: Response(payload={"data": {"translations": None}}))
    logs = []
    assert client.translate_batch(["a"], "pt", logs.append, None) is None
    assert logs == ["[ERRO] O Google Cloud Translation devolveu uma resposta inválida."]


@pytest.mark.parametrize(("translations", "mensagem"), [
    ("ab", "[ERRO] O Google Cloud Translation devolveu um lote incompleto."),
    (["x", "y"], "[ERRO] O Google Cloud Translation devolveu uma tradução vazia."),
    ([{"translatedText": "x"}, {"translatedText": 5}], "[ERRO] O Google Cloud Translation devolveu uma tradução vazia."),
])
def test_malformed_translations_name_the_problem(translations, mensagem):
    client = GoogleCloudTranslator("k", "en", "pt",
                                   post=lambda *a, **k: Response(payload={"data": {"translations": translations}}))
    logs = []
    assert client.translate_batch(["a", "b"], "pt", logs.append, None) is None
    assert logs == [mensagem]


def test_cancel_between_groups_and_after_the_last_one(monkeypatch):
    monkeypatch.setattr(gct, "MAX_SEGMENTS", 1)
    for grupos in (1, 2):
        cancel = Event()
        calls = []
        post = echo_post(calls)

        def cancelling_post(*a, _post=post, _cancel=cancel, **k):
            _cancel.set()
            return _post(*a, **k)

        client = GoogleCloudTranslator("k", "en", "pt", post=cancelling_post)
        assert client.translate_batch(["a", "b"][:grupos], "pt", print, cancel) is None
        assert len(calls) == 1


def test_the_target_given_at_build_time_wins_and_the_call_target_fills_in():
    calls = []
    GoogleCloudTranslator("k", "en", "pt", post=echo_post(calls)).translate_batch(["x"], "es", print, None)
    GoogleCloudTranslator("k", None, "", post=echo_post(calls)).translate_batch(["x"], "es", print, None)
    assert [c[1]["json"] for c in calls] == [
        {"q": ["x"], "target": "pt", "format": "text", "source": "en"},
        {"q": ["x"], "target": "es", "format": "text"},
    ]
