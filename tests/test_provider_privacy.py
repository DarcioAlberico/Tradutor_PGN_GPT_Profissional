import importlib

import pytest


@pytest.mark.parametrize("provider", ["anthropic", "openai", "deepseek"])
def test_language_model_notice_identifies_data_destination_and_policy(provider):
    provider_privacy = importlib.import_module("tradutor_pgn.provider_privacy")
    notice = provider_privacy.notice_for(provider)
    assert notice.key == f"privacy-v1:{provider}"
    assert notice.endpoint.startswith("https://")
    assert notice.policy_url.startswith("https://")
    assert "comentários" in notice.message.lower()
    assert "glossário" in notice.message.lower()
    assert "todas as regras automáticas" in notice.message.lower()
    assert "sugestões" in notice.message.lower()
    assert "custo" in notice.message.lower()


def test_libre_consent_is_scoped_to_the_exact_validated_endpoint_without_storing_it():
    provider_privacy = importlib.import_module("tradutor_pgn.provider_privacy")
    first = provider_privacy.notice_for("libretranslate", "https://example.org/api/")
    same = provider_privacy.notice_for("libretranslate", "https://example.org/api")
    other = provider_privacy.notice_for("libretranslate", "https://other.example/api")
    assert first.key == same.key and first.key != other.key
    assert "example.org" not in first.key
    assert first.endpoint == "https://example.org/api"
    assert first.endpoint in first.message
    assert "operador" in first.message.lower()


def test_libre_http_notice_explains_unencrypted_transport():
    provider_privacy = importlib.import_module("tradutor_pgn.provider_privacy")
    notice = provider_privacy.notice_for("libretranslate", "http://127.0.0.1:5000")
    assert "sem criptografia" in notice.message.lower()
    assert "chave" in notice.message.lower()


@pytest.mark.parametrize("url", ["https://user:secret@example.org", "not-a-url", "https://example.org/?key=secret"])
def test_libre_consent_rejects_unsafe_or_invalid_endpoint(url):
    provider_privacy = importlib.import_module("tradutor_pgn.provider_privacy")
    with pytest.raises(ValueError):
        provider_privacy.notice_for("libretranslate", url)


def test_unknown_provider_does_not_receive_a_default_notice():
    provider_privacy = importlib.import_module("tradutor_pgn.provider_privacy")
    with pytest.raises(ValueError):
        provider_privacy.notice_for("unknown")
