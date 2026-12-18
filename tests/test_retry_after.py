from datetime import datetime, timezone
from email.utils import format_datetime
from unittest.mock import patch

from tradutor_pgn import translation_api


class Response:
    def __init__(self, status, retry_after=None):
        self.status_code = status
        self.headers = {} if retry_after is None else {'Retry-After': retry_after}

    def json(self):
        return [[['Jogada', 'Move']]]


class Session:
    def __init__(self, retry_after, status=429):
        self.responses = [Response(status, retry_after), Response(200)]
        self.calls = 0

    def get(self, *_args, **_kwargs):
        self.calls += 1
        return self.responses.pop(0)


def test_server_delay_seconds_is_minimum_before_retry():
    session = Session('45')
    with patch.object(translation_api.time, 'sleep') as sleep, \
         patch.object(translation_api, 'retry_delay_seconds', return_value=3):
        assert translation_api.translate_text_chunk('Move', 'pt', session=session) == 'Jogada'
    sleep.assert_called_once_with(45)
    assert session.calls == 2


def test_http_date_is_parsed_against_current_time():
    date = format_datetime(datetime(2026, 11, 7, 12, 1, 0, tzinfo=timezone.utc), usegmt=True)
    assert translation_api.parse_retry_after(date, now=1794052800) == 60
    assert translation_api.parse_retry_after('000000000000000000000000') == 0


def test_invalid_value_falls_back_to_existing_backoff():
    session = Session('not-a-date', status=503)
    with patch.object(translation_api.time, 'sleep') as sleep, \
         patch.object(translation_api, 'retry_delay_seconds', return_value=3):
        assert translation_api.translate_text_chunk('Move', 'pt', session=session) == 'Jogada'
    sleep.assert_called_once_with(3)


def test_excessive_server_delay_stops_instead_of_retrying_early():
    session = Session('999999999999999999999999')
    pacer = translation_api.RequestPacer()
    with patch.object(translation_api.time, 'sleep') as sleep:
        assert translation_api.translate_text_chunk('Move', 'pt', session=session, pacer=pacer) is None
        assert translation_api.translate_text_chunk('Another', 'pt', session=session, pacer=pacer) is None
    sleep.assert_not_called()
    assert session.calls == 1
    assert pacer.rate_limited == 1


def test_cancellation_interrupts_server_wait_before_next_request():
    session = Session('45')

    class CancelDuringWait:
        def is_set(self):
            return False

        def wait(self, timeout):
            assert timeout >= 45
            return True

    assert translation_api.translate_text_chunk(
        'Move', 'pt', session=session, cancel_flag=CancelDuringWait()
    ) is None
    assert session.calls == 1


def test_last_retry_after_is_honored_by_next_comment_in_same_run():
    session = Session('5')
    session.responses = [Response(429, '5'), Response(429, '5'), Response(429, '5'), Response(200)]
    pacer = translation_api.RequestPacer()
    now = [100.0]
    sleeps = []

    def sleep(delay):
        sleeps.append(delay)
        now[0] += delay

    with patch.object(translation_api.time, 'monotonic', side_effect=lambda: now[0]), \
         patch.object(translation_api.time, 'sleep', side_effect=sleep), \
         patch.object(translation_api, 'retry_delay_seconds', return_value=1):
        assert translation_api.translate_text_chunk('Move', 'pt', session=session, pacer=pacer) is None
        assert translation_api.translate_text_chunk('Next', 'pt', session=session, pacer=pacer) == 'Jogada'
    assert sleeps == [5, 5, 5]


def test_cancel_flag_without_wait_is_checked_during_server_delay():
    session = Session('45')

    class CancelFlag:
        cancelled = False

        def is_set(self):
            return self.cancelled

    flag = CancelFlag()
    with patch.object(translation_api.time, 'sleep', side_effect=lambda _delay: setattr(flag, 'cancelled', True)) as sleep:
        assert translation_api.translate_text_chunk('Move', 'pt', session=session, cancel_flag=flag) is None
    assert sleep.call_args.args[0] <= 0.5
    assert session.calls == 1


def test_cancellation_interrupts_backoff_without_retry_after():
    session = Session(None)

    class CancelDuringWait:
        def is_set(self):
            return False

        def wait(self, delay):
            assert delay > 0
            return True

    with patch.object(translation_api.time, 'sleep'):
        assert translation_api.translate_text_chunk(
            'Move', 'pt', session=session, cancel_flag=CancelDuringWait()
        ) is None
    assert session.calls == 1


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


class TracingSession:
    def __init__(self, trace, responses):
        self.trace = trace
        self.responses = list(responses)
        self.calls = 0

    def get(self, *_args, **_kwargs):
        self.calls += 1
        response = self.responses.pop(0)
        self.trace.append(('get', response.status_code))
        return response


def _traced_pacer(trace, fail_defer=False):
    return translation_api.RequestPacer(
        shared_cooldown=TracingShared(trace, fail_defer),
        on_event=lambda event: trace.append(('event', event.signal)),
    )


def test_the_order_of_waits_attempts_events_and_logs_is_fixed():
    trace = []
    pacer = _traced_pacer(trace)
    session = TracingSession(trace, [Response(429, '7'), Response(503), Response(200)])
    now = [100.0]

    def sleep(delay):
        trace.append(('sleep', delay))
        now[0] += delay

    with patch.object(translation_api.time, 'monotonic', side_effect=lambda: now[0]), \
         patch.object(translation_api.time, 'sleep', side_effect=sleep), \
         patch.object(translation_api, 'retry_delay_seconds', return_value=2):
        result = translation_api.translate_text_chunk(
            'Move', 'pt', lambda message: trace.append(('log', message)), session=session, pacer=pacer,
        )

    assert result == 'Jogada'
    assert trace == [
        'wait', ('get', 429), ('defer', 30.0), ('event', 'http_429'),
        ('log', '[ERRO API] Codigo HTTP 429; tentativa 1/3'), ('sleep', 7.0),
        'wait', ('get', 503), ('log', '[ERRO API] Codigo HTTP 503; tentativa 2/3'), ('sleep', 2),
        'wait', ('get', 200),
    ]
    assert pacer.retry_after_not_before == 0.0
    assert pacer.rate_limited == 1
    assert pacer.metrics.attempts == 3 and pacer.metrics.rate_limited == 1


def test_a_too_long_wait_blocks_the_run_and_says_why():
    trace = []
    pacer = _traced_pacer(trace)
    session = TracingSession(trace, [Response(429, '7200')])
    with patch.object(translation_api.time, 'sleep') as sleep:
        result = translation_api.translate_text_chunk(
            'Move', 'pt', lambda message: trace.append(('log', message)), session=session, pacer=pacer,
        )
    assert result is None
    sleep.assert_not_called()
    assert trace == [
        'wait', ('get', 429), ('defer', 7200.0), ('event', 'http_429'),
        ('log', '[ERRO API] Espera solicitada muito longa; novas tentativas interrompidas nesta execução.'),
    ]
    assert pacer.retry_after_blocked


def test_a_forbidden_response_defers_the_shared_control_then_fails():
    trace = []
    pacer = _traced_pacer(trace)
    session = TracingSession(trace, [Response(403, '600')])
    result = translation_api.translate_text_chunk(
        'Move', 'pt', lambda message: trace.append(('log', message)), session=session, pacer=pacer,
    )
    assert result is None
    assert trace == ['wait', ('get', 403), ('defer', 600.0), ('log', '[ERRO API] Codigo HTTP 403')]


def test_a_forbidden_response_that_cannot_be_recorded_stops_without_the_status_log():
    trace = []
    pacer = _traced_pacer(trace, fail_defer=True)
    session = TracingSession(trace, [Response(403)])
    result = translation_api.translate_text_chunk(
        'Move', 'pt', lambda message: trace.append(('log', message)), session=session, pacer=pacer,
    )
    assert result is None
    assert trace == [
        'wait', ('get', 403), ('defer', 300.0),
        ('log', '[ERRO API] Não foi possível salvar o controle compartilhado de espera.'),
    ]
    assert pacer.retry_after_blocked


class _CancelOnWait:
    """Flag com `wait`: liga o cancelamento durante a espera e devolve `answer`."""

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


def test_cancelling_the_pending_server_wait_sends_nothing():
    for answer in (True, False):
        trace = []
        pacer = _traced_pacer(trace)
        session = TracingSession(trace, [Response(200)])
        flag = _CancelOnWait(answer)
        with patch.object(translation_api.time, 'monotonic', return_value=100.0):
            pacer.retry_after_not_before = 150.0
            result = translation_api.translate_text_chunk(
                'Move', 'pt', session=session, pacer=pacer, cancel_flag=flag,
            )
        assert result is None
        assert flag.waits == [50.0]
        assert trace == []
        assert pacer.retry_after_not_before == 150.0


def test_a_pending_server_wait_is_honored_then_cleared():
    trace = []
    pacer = _traced_pacer(trace)
    session = TracingSession(trace, [Response(200)])
    with patch.object(translation_api.time, 'monotonic', return_value=100.0), \
         patch.object(translation_api.time, 'sleep', side_effect=lambda delay: trace.append(('sleep', delay))):
        pacer.retry_after_not_before = 112.5
        assert translation_api.translate_text_chunk('Move', 'pt', session=session, pacer=pacer) == 'Jogada'
    assert trace == [('sleep', 12.5), 'wait', ('get', 200)]
    assert pacer.retry_after_not_before == 0.0


def test_a_cancel_noticed_after_the_backoff_skips_the_next_shared_check():
    trace = []
    pacer = _traced_pacer(trace)
    session = TracingSession(trace, [Response(503), Response(200)])
    flag = _CancelOnWait(False)
    with patch.object(translation_api, 'retry_delay_seconds', return_value=3):
        result = translation_api.translate_text_chunk(
            'Move', 'pt', session=session, pacer=pacer, cancel_flag=flag,
        )
    assert result is None
    assert flag.waits == [3]
    assert trace == ['wait', ('get', 503)]
