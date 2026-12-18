from unittest.mock import patch

from tradutor_pgn.deep_translation import DeepTranslatorAdapter
from tradutor_pgn.translation_api import RequestPacer


class Response:
    def __init__(self, status, retry_after=None):
        self.status_code = status
        self.headers = {} if retry_after is None else {'Retry-After': retry_after}
        self.text = '<div class="result-container">Bom jogo</div>'
        self.closed = False

    def close(self):
        self.closed = True


def test_deep_translator_honors_server_wait_on_next_comment():
    first, second = Response(429, '45'), Response(200)
    responses = [first, second]
    pacer = RequestPacer(base_range=(0, 0))
    now = [100.0]
    waits = []

    def sleep(delay):
        waits.append(delay)
        now[0] += delay

    with patch('tradutor_pgn.deep_translation.requests.get', side_effect=lambda *a, **kw: responses.pop(0)) as get, \
         patch('time.monotonic', side_effect=lambda: now[0]), patch('time.sleep', side_effect=sleep):
        adapter = DeepTranslatorAdapter('en', 'pt')
        assert adapter.translate('Bad position', pacer=pacer) is None
        assert adapter.translate('Good game', pacer=pacer) == 'Bom jogo'
    assert waits == [45]
    assert get.call_count == 2
    assert first.closed
    assert pacer.rate_limited == 1


def test_deep_translator_does_not_retry_during_excessive_server_wait():
    first = Response(429, '999999999999999999999')
    with patch('tradutor_pgn.deep_translation.requests.get', return_value=first) as get:
        adapter = DeepTranslatorAdapter('en', 'pt')
        assert adapter.translate('first') is None
        assert adapter.translate('second') is None
    assert get.call_count == 1
    assert first.closed


def test_deep_translator_can_cancel_while_waiting():
    first = Response(503, '45')

    class CancelDuringWait:
        def is_set(self):
            return False

        def wait(self, delay):
            assert 44 <= delay <= 45
            return True

    with patch('tradutor_pgn.deep_translation.requests.get', return_value=first) as get:
        adapter = DeepTranslatorAdapter('en', 'pt')
        assert adapter.translate('first') is None
        assert adapter.translate('second', cancel_flag=CancelDuringWait()) is None
    assert get.call_count == 1
    assert first.closed


def test_cooldown_survives_caller_omitting_the_pacer_on_next_call():
    responses = [Response(429, '45'), Response(200)]
    now = [100.0]
    waits = []

    def sleep(delay):
        waits.append(delay)
        now[0] += delay

    with patch('tradutor_pgn.deep_translation.requests.get', side_effect=lambda *a, **kw: responses.pop(0)), \
         patch('time.monotonic', side_effect=lambda: now[0]), patch('time.sleep', side_effect=sleep):
        adapter = DeepTranslatorAdapter('en', 'pt')
        assert adapter.translate('first', pacer=RequestPacer(base_range=(0, 0))) is None
        assert adapter.translate('second') == 'Bom jogo'
    assert waits == [45]


class TracingShared:
    """Controle compartilhado falso que anota cada chamada no mesmo traco."""

    def __init__(self, trace, fail_defer=False):
        self.trace = trace
        self.fail_defer = fail_defer

    def wait(self, cancel_flag=None):
        self.trace.append('wait')
        return True

    def defer(self, delay):
        self.trace.append(('defer', delay))
        if self.fail_defer:
            raise OSError('private path')


def _traced(trace, fail_defer=False, **kwargs):
    return RequestPacer(
        shared_cooldown=TracingShared(trace, fail_defer),
        on_event=lambda event: trace.append(('event', event.signal)),
        provider='deep-translator',
        **kwargs,
    )


def _traced_get(trace, response):
    def get(*_args, **_kwargs):
        trace.append(('get', response.status_code))
        return response
    return get


def _log_into(trace):
    return lambda message: trace.append(('log', message))


def test_a_429_records_the_shared_wait_before_the_event_and_the_log():
    trace = []
    pacer = _traced(trace)
    with patch('tradutor_pgn.deep_translation.requests.get', side_effect=_traced_get(trace, Response(429, '45'))), \
         patch('time.monotonic', return_value=100.0):
        adapter = DeepTranslatorAdapter('en', 'pt')
        assert adapter.translate('Good game', _log_into(trace), pacer=pacer) is None
    assert trace == [
        'wait', ('get', 429), ('defer', 45.0), ('event', 'http_429'),
        ('log', '[ERRO deep-translator] Servidor temporariamente indisponível (HTTP 429).'),
    ]
    assert pacer.retry_after_not_before == 145.0
    assert adapter._retry_control.retry_after_not_before == 145.0
    assert pacer.rate_limited == 1


def test_a_429_that_cannot_be_recorded_stops_without_the_server_log():
    trace = []
    pacer = _traced(trace, fail_defer=True)
    with patch('tradutor_pgn.deep_translation.requests.get', side_effect=_traced_get(trace, Response(429, '45'))):
        adapter = DeepTranslatorAdapter('en', 'pt')
        assert adapter.translate('Good game', _log_into(trace), pacer=pacer) is None
    assert trace == [
        'wait', ('get', 429), ('defer', 45.0),
        ('log', '[ERRO API] Não foi possível salvar o controle compartilhado de espera.'),
        ('event', 'http_429'),
    ]
    assert pacer.retry_after_not_before == 0.0
    assert adapter._retry_control.retry_after_not_before == 0.0


def test_a_503_defers_only_when_the_server_names_a_wait():
    for header, expected in ((None, []), ('10', [('defer', 10.0)])):
        trace = []
        pacer = _traced(trace)
        with patch('tradutor_pgn.deep_translation.requests.get', side_effect=_traced_get(trace, Response(503, header))):
            assert DeepTranslatorAdapter('en', 'pt').translate('Good game', _log_into(trace), pacer=pacer) is None
        assert trace == ['wait', ('get', 503), *expected,
                         ('log', '[ERRO deep-translator] Servidor temporariamente indisponível (HTTP 503).')]
        assert pacer.rate_limited == 0


def test_a_403_defers_at_least_five_minutes_and_is_not_a_rate_limit():
    trace = []
    pacer = _traced(trace)
    with patch('tradutor_pgn.deep_translation.requests.get', side_effect=_traced_get(trace, Response(403))):
        assert DeepTranslatorAdapter('en', 'pt').translate('Good game', _log_into(trace), pacer=pacer) is None
    assert trace == ['wait', ('get', 403), ('defer', 300.0),
                     ('log', '[ERRO deep-translator] Servidor temporariamente indisponível (HTTP 403).')]


def test_the_library_limit_slows_down_and_says_so():
    from deep_translator.exceptions import TooManyRequests

    trace = []
    pacer = _traced(trace)
    adapter = DeepTranslatorAdapter('en', 'pt')
    with patch.object(adapter.client, 'translate', side_effect=TooManyRequests()):
        assert adapter.translate('Good game', _log_into(trace), pacer=pacer) is None
    assert trace == [('event', 'library_limit'), ('log', '[ERRO deep-translator] Limite de requisicoes atingido.')]
    assert pacer.rate_limited == 1


def test_an_unexpected_failure_names_only_the_error_type():
    trace = []
    adapter = DeepTranslatorAdapter('en', 'pt')
    with patch.object(adapter.client, 'translate', side_effect=ValueError('private text')):
        assert adapter.translate('private text', _log_into(trace)) is None
    assert trace == [('log', '[ERRO deep-translator] Falha na tradução (ValueError).')]
    assert adapter.client._before_http is None and adapter.client._metrics is None
    assert adapter._last_request_finished is not None


def test_an_empty_answer_fails_without_counting_as_clean():
    pacer = RequestPacer(base_range=(0, 0))
    pacer.record_rate_limited()
    adapter = DeepTranslatorAdapter('en', 'pt')
    for answer in ('   ', None):
        with patch.object(adapter.client, 'translate', return_value=answer):
            assert adapter.translate('Good game', pacer=pacer) is None
    assert pacer.clean_run == 0
    with patch.object(adapter.client, 'translate', return_value='  Bom jogo  '):
        assert adapter.translate('Good game', pacer=pacer) == 'Bom jogo'
    assert pacer.clean_run == 1


class _CancelOnWait:
    def __init__(self, answer):
        self.answer = answer
        self.cancelled = False
        self.waits = []

    def is_set(self):
        return self.cancelled

    def wait(self, delay):
        self.waits.append(delay)
        # Ou o `wait` avisa, ou o flag fica ligado: os dois tem de bastar.
        self.cancelled = not self.answer
        return self.answer


def test_cancelling_the_pace_between_requests_sends_nothing():
    for answer in (True, False):
        adapter = DeepTranslatorAdapter('en', 'pt')
        adapter._last_request_finished = 98.0
        flag = _CancelOnWait(answer)
        with patch.object(adapter.client, 'translate', return_value='Bom jogo') as translate, \
             patch('time.monotonic', return_value=100.0):
            assert adapter.translate('Good game', cancel_flag=flag, pacer=RequestPacer(base_range=(5, 5))) is None
        assert flag.waits == [3.0]
        translate.assert_not_called()


def test_the_pace_between_requests_sleeps_only_the_rest_of_the_interval():
    adapter = DeepTranslatorAdapter('en', 'pt')
    adapter._last_request_finished = 98.0
    with patch.object(adapter.client, 'translate', return_value='Bom jogo'), \
         patch('time.monotonic', return_value=100.0), patch('time.sleep') as sleep:
        assert adapter.translate('Good game', pacer=RequestPacer(base_range=(5, 5))) == 'Bom jogo'
        assert adapter.translate('Good game', pacer=RequestPacer(base_range=(0, 0))) == 'Bom jogo'
    sleep.assert_called_once_with(3.0)
