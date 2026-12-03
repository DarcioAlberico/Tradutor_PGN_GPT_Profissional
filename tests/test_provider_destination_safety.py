from threading import Event

import pytest

from tradutor_pgn import llm_providers
from tradutor_pgn.llm_providers import LLMTranslator, PROVIDERS


def test_unofficial_google_does_not_follow_redirects():
    from tradutor_pgn.translation_api import translate_text
    calls = []
    class Response:
        status_code = 307
    class Session:
        def get(self, url, **kwargs):
            calls.append(kwargs)
            return Response()
    assert translate_text("private comment", "pt", session=Session()) is None
    assert calls[0]["allow_redirects"] is False


def test_deep_translator_does_not_follow_redirects(monkeypatch):
    from deep_translator.exceptions import RequestError
    from tradutor_pgn import deep_translation
    calls = []
    class Response:
        status_code = 307
        def close(self):
            pass
    def get(*args, **kwargs):
        calls.append(kwargs)
        return Response()
    monkeypatch.setattr(deep_translation.requests, "get", get)
    client = deep_translation.timed_google_translator("en", "pt")
    with pytest.raises(RequestError):
        client.translate("private comment")
    assert calls[0]["allow_redirects"] is False


def test_google_network_errors_do_not_leak_comments_to_logs(monkeypatch):
    import requests
    from tradutor_pgn import translation_api
    logs = []
    class Session:
        def get(self, url, **kwargs):
            raise requests.ConnectionError("url contains private comment")
    monkeypatch.setattr(translation_api.time, "sleep", lambda *_: None)
    assert translation_api.translate_text("private comment", "pt", logs.append, session=Session()) is None
    assert "private comment" not in " ".join(logs)


def test_llm_network_errors_do_not_leak_comments_to_logs(monkeypatch):
    import requests
    logs = []
    class Session:
        def post(self, url, **kwargs):
            raise requests.ConnectionError("private comment and secret")
    monkeypatch.setattr(llm_providers.time, "sleep", lambda *_: None)
    translator = LLMTranslator(PROVIDERS["openai"], "model", "secret", "en", "pt")
    translator._client = Session()
    assert translator.translate_batch(["private comment"], "pt", logs.append, Event()) is None
    assert "private comment" not in " ".join(logs)
    assert "secret" not in " ".join(logs)


def test_provider_error_body_does_not_leak_payload_to_logs():
    logs = []
    class Response:
        status_code = 400
        text = "private comment and secret"
    class Session:
        def post(self, url, **kwargs):
            return Response()
    translator = LLMTranslator(PROVIDERS["openai"], "model", "secret", "en", "pt")
    translator._client = Session()
    assert translator.translate_batch(["private comment"], "pt", logs.append, Event()) is None
    assert "private comment" not in " ".join(logs)
    assert "secret" not in " ".join(logs)


def test_credential_check_does_not_display_secret_from_error_response():
    class Response:
        status_code = 503
        text = "upstream reflected secret"
    class Session:
        def get(self, url, **kwargs):
            return Response()
    ok, message = llm_providers.check_credentials("openai", "model", api_key="secret", session=Session())
    assert not ok
    assert "503" in message
    assert "secret" not in message


def test_malformed_model_item_does_not_leak_content_into_logs_or_usage():
    import json
    class Response:
        status_code = 200
        def json(self):
            return {"choices": [{"finish_reason": "stop", "message": {
                "content": json.dumps({"itens": [{"traducao": "private comment"}]})
            }}], "usage": {}}
    class Session:
        def post(self, url, **kwargs):
            return Response()
    logs = []
    translator = LLMTranslator(PROVIDERS["openai"], "model", "fake-key", "en", "pt")
    translator._client = Session()
    assert translator.translate_batch(["private comment"], "pt", logs.append, Event()) is None
    assert "private comment" not in " ".join(logs)
    assert "private comment" not in " ".join(translator.usage.problems)


@pytest.mark.parametrize("provider", ["openai", "deepseek"])
def test_chat_redirect_does_not_forward_comments_to_another_endpoint(provider):
    calls = []
    class Response:
        status_code = 307
        text = "redirect"
    class Session:
        def post(self, url, **kwargs):
            calls.append((url, kwargs))
            return Response()
    translator = LLMTranslator(PROVIDERS[provider], "model", "fake-key", "en", "pt")
    translator._client = Session()
    assert translator.translate_batch(["private comment"], "pt", lambda _: None, Event()) is None
    assert len(calls) == 1
    assert calls[0][1]["allow_redirects"] is False


def test_anthropic_client_ignores_base_url_environment_and_disables_redirects(monkeypatch):
    pytest.importorskip("anthropic")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://other.example")
    translator = LLMTranslator(PROVIDERS["anthropic"], "model", "fake-key", "en", "pt")
    client = translator._anthropic_client()
    try:
        assert str(client.base_url).rstrip("/") == "https://api.anthropic.com"
        assert client._client.follow_redirects is False
    finally:
        client.close()


def test_anthropic_notice_matches_provider_endpoint():
    from tradutor_pgn.provider_privacy import notice_for
    assert notice_for("anthropic").endpoint == llm_providers.PROVIDERS["anthropic"].base_url
