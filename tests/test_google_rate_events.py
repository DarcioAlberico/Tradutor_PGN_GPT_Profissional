from unittest.mock import patch

import pytest
from deep_translator.exceptions import TooManyRequests

from test_google_shared_network import Response, Shared
from tradutor_pgn.deep_translation import DeepTranslatorAdapter
from tradutor_pgn.translation_api import RequestPacer, translate_text_chunk
from tradutor_pgn.translation_events import RateLimited, format_translation_event


@pytest.mark.parametrize("provider", ["google", "deep-translator"])
def test_429_emits_one_private_event_per_actual_response(provider):
    events = []
    pacer = RequestPacer(base_range=(0, 0), shared_cooldown=Shared(), on_event=events.append, provider=provider)
    with patch("requests.get", return_value=Response(429)) as request, \
         patch("tradutor_pgn.translation_api.time.sleep"):
        if provider == "google":
            translate_text_chunk("private text", "pt", pacer=pacer)
        else:
            DeepTranslatorAdapter("en", "pt").translate("private text", pacer=pacer)
    assert len(events) == request.call_count
    assert all(event == RateLimited(provider, "http_429") for event in events)
    assert "private text" not in repr(events)
    assert "429" in format_translation_event(events[0])


def test_generic_library_limit_does_not_claim_http_status():
    events = []
    pacer = RequestPacer(on_event=events.append, provider="deep-translator")
    with patch("tradutor_pgn.deep_translation.timed_google_translator") as factory:
        factory.return_value.translate.side_effect = TooManyRequests()
        DeepTranslatorAdapter("en", "pt").translate("private", pacer=pacer)
    assert events == [RateLimited("deep-translator", "library_limit")]
    assert "429" not in format_translation_event(events[0])


def test_forbidden_response_is_not_a_rate_limit_event():
    events = []
    pacer = RequestPacer(shared_cooldown=Shared(), on_event=events.append, provider="google")
    with patch("requests.get", return_value=Response(403)):
        translate_text_chunk("private", "pt", pacer=pacer)
    assert events == []


def test_observer_error_does_not_disable_rate_control():
    calls = []
    def observer(_event):
        calls.append(True)
        raise RuntimeError("observer")
    pacer = RequestPacer(on_event=observer, provider="google")
    pacer.record_rate_limited()
    pacer.notify_rate_limited()
    assert calls == [True]
    assert pacer.rate_limited == 1 and pacer.multiplier > 1


@pytest.mark.parametrize("provider", ["google", "deep-translator"])
def test_event_is_delivered_after_shared_cooldown_recording(provider):
    shared = Shared()
    observed = []
    pacer = RequestPacer(shared_cooldown=shared, provider=provider,
                         on_event=lambda event: observed.append((event, tuple(shared.delays))))
    with patch("requests.get", return_value=Response(429)), patch("tradutor_pgn.translation_api.time.sleep"):
        if provider == "google":
            translate_text_chunk("private", "pt", pacer=pacer)
        else:
            DeepTranslatorAdapter("en", "pt").translate("private", pacer=pacer)
    assert observed and all(delays and delays[-1] == 30 for _event, delays in observed)


def test_event_is_emitted_even_if_shared_cooldown_cannot_be_written():
    class CannotWrite(Shared):
        def defer(self, delay):
            raise OSError("private path")
    events = []
    pacer = RequestPacer(shared_cooldown=CannotWrite(), provider="google", on_event=events.append)
    with patch("requests.get", return_value=Response(429)) as request:
        assert translate_text_chunk("private", "pt", pacer=pacer) is None
    assert request.call_count == 1 and pacer.retry_after_blocked
    assert events == [RateLimited("google", "http_429")]
    assert "private" not in repr(events)
