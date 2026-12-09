import pytest


def _retry():
    from apps.telegram_bot.telegram_receiver import _call_with_retry
    return _call_with_retry


def test_retry_succeeds_after_failures():
    calls, slept = [], []

    def fn():
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("reset")
        return "ok"

    assert _retry()(fn, sleep=slept.append) == "ok"
    assert len(calls) == 3 and slept == [2, 4]


def test_retry_gives_up_after_three_retries():
    calls, slept = [], []

    def fn():
        calls.append(1)
        raise ConnectionError("reset")

    with pytest.raises(ConnectionError):
        _retry()(fn, sleep=slept.append)
    assert len(calls) == 4 and slept == [2, 4, 8]  # 처음 1회 + 다시 3회


def test_retry_no_wait_on_success():
    slept = []
    assert _retry()(lambda: 1, sleep=slept.append) == 1 and slept == []
