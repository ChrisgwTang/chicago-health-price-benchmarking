import pytest
import requests

from ingest.http import PoliteSession


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.sleeps = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(round(s, 3))
        self.t += s


class Resp:
    def __init__(self, status, headers=None):
        self.status_code = status
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)

    def close(self):
        pass


class FakeSession:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.headers = {}
        self.calls = 0

    def request(self, method, url, **kw):
        self.calls += 1
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def make(outcomes, **kw):
    clock = FakeClock()
    s = PoliteSession(session=FakeSession(outcomes), clock=clock.now, sleep=clock.sleep, **kw)
    return s, clock


def test_enforces_one_request_per_interval():
    s, clock = make([Resp(200), Resp(200), Resp(200)], min_interval=1.0)
    for _ in range(3):
        s.get("https://x")
    assert clock.sleeps == [1.0, 1.0]


def test_retries_5xx_with_exponential_backoff_then_succeeds():
    s, clock = make([Resp(503), Resp(502), Resp(200)], min_interval=0, backoff_base=2.0)
    assert s.get("https://x").status_code == 200
    assert clock.sleeps == [1.0, 2.0]  # 2**0, 2**1


def test_honors_numeric_retry_after():
    s, clock = make([Resp(429, {"Retry-After": "7"}), Resp(200)], min_interval=0)
    s.get("https://x")
    assert clock.sleeps == [7.0]


def test_retries_connection_errors_and_gives_up():
    errs = [requests.ConnectionError("down")] * 3
    s, _ = make(errs, min_interval=0, max_retries=2)
    with pytest.raises(requests.ConnectionError):
        s.get("https://x")
    assert s.session.calls == 3


def test_404_is_not_retried():
    s, _ = make([Resp(404)], min_interval=0)
    with pytest.raises(requests.HTTPError):
        s.get("https://x")
    assert s.session.calls == 1
