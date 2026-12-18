from threading import Event

import requests

from tradutor_pgn.libre_translation import LibreTranslator, check_instance


class Response:
    def __init__(self, status, payload):
        self.status_code = status
        self.payload = payload
        self.closed = False

    def json(self):
        return self.payload

    def close(self):
        self.closed = True


def test_connection_test_checks_language_pair_without_sending_comments():
    calls = []
    response = Response(200, [{"code": "en", "targets": ["pt"]}, {"code": "pt", "targets": ["en"]}])
    def get(url, **kwargs):
        calls.append((url, kwargs))
        return response
    ok, message = check_instance("http://localhost:5000", "en", "pt", get=get)
    assert ok and "en" in message and "pt" in message
    assert calls[0][0] == "http://localhost:5000/languages"
    assert "json" not in calls[0][1] and calls[0][1]["allow_redirects"] is False
    assert response.closed


def test_connection_test_reports_unsupported_pair_and_bad_response():
    ok, message = check_instance("http://localhost:5000", "en", "pt", get=lambda *a, **k: Response(200, [{"code": "en", "targets": ["es"]}]))
    assert not ok and "idioma" in message.lower()
    ok, _ = check_instance("http://localhost:5000", "en", "pt", get=lambda *a, **k: Response(200, {"secret": "x"}))
    assert not ok


def test_connection_test_auto_detect_requires_available_destination():
    ok, _ = check_instance("http://localhost:5000", "", "pt", get=lambda *a, **k: Response(200, [{"code": "en", "targets": ["pt"]}]))
    assert ok
    ok, _ = check_instance("http://localhost:5000", "", "pt", get=lambda *a, **k: Response(200, [{"code": "en", "targets": ["es"]}]))
    assert not ok


def test_network_errors_produce_specific_diagnostics_without_exception_text():
    for exception, expected in [(requests.Timeout("private"), "tempo"),
                                (requests.ConnectionError("private"), "conexão"),
                                (requests.exceptions.SSLError("private"), "certificado")]:
        def post(*args, **kwargs):
            raise exception
        logs = []
        LibreTranslator("http://localhost:5000", None, "en", "pt", post=post).translate_batch(["secret"], "pt", logs.append, Event())
        assert expected in logs[0].lower()
        assert "private" not in logs[0] and "secret" not in logs[0]


def test_http_rate_limit_and_authentication_are_explained():
    for status, expected in [(429, "limite"), (403, "chave"), (401, "chave")]:
        logs = []
        response = Response(status, {"error": "secret"})
        LibreTranslator("http://localhost:5000", "secret", "en", "pt", post=lambda *a, **k: response).translate_batch(["text"], "pt", logs.append, Event())
        assert expected in logs[0].lower() and str(status) in logs[0]
        assert "secret" not in logs[0] and response.closed


def test_settings_check_runs_in_background_and_updates_the_ui(monkeypatch):
    from types import SimpleNamespace
    from tradutor_pgn import settings_window

    tasks, scheduled = [], []
    class Thread:
        def __init__(self, target, **kwargs):
            self.target = target
        def start(self):
            tasks.append(self.target)
    class Widget:
        def configure(self, **kwargs):
            self.values = kwargs
    monkeypatch.setattr(settings_window.threading, "Thread", Thread)
    monkeypatch.setattr(settings_window, "check_instance", lambda url, source, target: (True, "servidor disponível"))
    window = settings_window.SettingsWindow.__new__(settings_window.SettingsWindow)
    window.libre_url_var = SimpleNamespace(get=lambda: "http://localhost:5000")
    window.app = SimpleNamespace(source_language=SimpleNamespace(get=lambda: "en"), target_language=SimpleNamespace(get=lambda: "pt"))
    window.win = SimpleNamespace(after=lambda delay, fn: scheduled.append(fn))
    window.libre_test_button = Widget()
    window.libre_test_label = Widget()
    window.test_libre_instance()
    assert window.libre_test_button.values["state"] == "disabled"
    assert len(tasks) == 1 and len(scheduled) == 1
    tasks.pop()()
    scheduled.pop()()
    assert window.libre_test_button.values["state"] == "normal"
    assert window.libre_test_label.values["text"] == "servidor disponível"


def _answer(status, payload):
    return lambda *a, **k: Response(status, payload)


def test_connection_test_names_each_failure_exactly():
    invalida = "O servidor devolveu uma lista de idiomas inválida."

    def raising(*_a, **_k):
        raise requests.ConnectionError("private")

    class Unreadable(Response):
        def json(self):
            raise ValueError("private")

    casos = [
        ("ftp://localhost:5000", _answer(200, []), "Endereço LibreTranslate inválido."),
        (None, _answer(200, []), "Endereço LibreTranslate inválido."),
        ("http://localhost:5000", _answer(500, {}),
         "LibreTranslate respondeu HTTP 500; confira a instância, os idiomas e a chave."),
        ("http://localhost:5000", raising,
         "Não foi possível estabelecer conexão com o LibreTranslate. Confira o endereço e se o servidor está em execução."),
        ("http://localhost:5000", lambda *a, **k: Unreadable(200, None), invalida),
    ]
    for payload in ([], ["en"], [{"code": 1, "targets": []}], [{"code": "en"}],
                    [{"code": "en", "targets": ["pt", 1]}], {"code": "en"}):
        casos.append(("http://localhost:5000", _answer(200, payload), invalida))
    for url, get, mensagem in casos:
        assert check_instance(url, "en", "pt", get=get) == (False, mensagem)


def test_connection_test_matches_source_and_target():
    par = "O servidor não oferece o par de idiomas selecionado. Instale os modelos correspondentes."
    langs = _answer(200, [{"code": "en", "targets": ["pt"]}, {"code": "es", "targets": ["fr"]}])
    assert check_instance("http://localhost:5000", "auto", "fr", get=langs) == (
        True, "Conexão disponível; idioma de origem auto e destino fr disponíveis.")
    assert check_instance("http://localhost:5000", "", "pt", get=langs) == (
        True, "Conexão disponível; idioma de origem automático e destino pt disponíveis.")
    assert check_instance("http://localhost:5000", "en", "fr", get=langs) == (False, par)
    assert check_instance("http://localhost:5000", "en", "", get=langs) == (False, par)
    vazio = _answer(200, [{"code": "en", "targets": [""]}])
    assert check_instance("http://localhost:5000", "en", "", get=vazio) == (False, par)


def test_batch_failures_after_the_request_are_explained():
    incompleto = "[ERRO] LibreTranslate devolveu um lote incompleto ou inválido."

    class Unreadable(Response):
        def json(self):
            raise ValueError("private")

    casos = [
        (Unreadable(200, None),
         "[ERRO] Não foi possível obter resposta válida do LibreTranslate. Confira se a instância está em execução."),
        (Response(200, ["not", "a dict"]),
         "[ERRO] Não foi possível obter resposta válida do LibreTranslate. Confira se a instância está em execução."),
        (Response(200, {}), incompleto),
        (Response(200, {"translatedText": "Olá mundo"}), incompleto),
        (Response(200, {"translatedText": ["Olá", "  "]}), incompleto),
        (Response(200, {"translatedText": ["Olá", 3]}), incompleto),
    ]
    for response, mensagem in casos:
        logs = []
        client = LibreTranslator("http://localhost:5000", None, "en", "pt", post=lambda *a, _r=response, **k: _r)
        assert client.translate_batch(["a", "b"], "pt", logs.append, Event()) is None
        assert logs == [mensagem]
        assert response.closed


def test_cancel_during_the_request_discards_the_answer_quietly():
    cancel = Event()
    logs = []

    def post(*_a, **_k):
        cancel.set()
        return Response(200, {"translatedText": ["Olá"]})

    client = LibreTranslator("http://localhost:5000", None, "en", "pt", post=post)
    assert client.translate_batch(["a"], "pt", logs.append, cancel) is None
    assert logs == []
    assert client.translate_batch(["a"], "pt", logs.append, None) == ["Olá"]
