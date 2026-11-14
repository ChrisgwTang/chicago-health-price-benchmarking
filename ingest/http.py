"""Polite HTTP: at most one request per `min_interval` seconds, retries with backoff."""
from __future__ import annotations

import logging
import time
from typing import Callable

import requests

log = logging.getLogger(__name__)

RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


class PoliteSession:
    def __init__(
        self,
        min_interval: float = 1.0,
        max_retries: int = 5,
        backoff_base: float = 2.0,
        backoff_cap: float = 300.0,
        timeout: tuple[float, float] = (30.0, 300.0),
        user_agent: str | None = None,
        session: requests.Session | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.backoff_cap = backoff_cap
        self.timeout = timeout
        self.session = session or requests.Session()
        if user_agent:
            self.session.headers["User-Agent"] = user_agent
        self._clock = clock
        self._sleep = sleep
        self._last_request: float | None = None

    def _wait_turn(self) -> None:
        if self._last_request is not None:
            wait = self.min_interval - (self._clock() - self._last_request)
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()

    def _backoff(self, attempt: int, retry_after: str | None) -> float:
        if retry_after and retry_after.strip().isdigit():
            return min(float(retry_after), self.backoff_cap)
        return min(self.backoff_base ** attempt, self.backoff_cap)

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        kwargs.setdefault("timeout", self.timeout)
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._wait_turn()
            retry_after = None
            try:
                resp = self.session.request(method, url, **kwargs)
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_error = exc
            else:
                if resp.status_code not in RETRY_STATUS:
                    resp.raise_for_status()  # non-retryable 4xx raises immediately
                    return resp
                retry_after = resp.headers.get("Retry-After")
                last_error = requests.HTTPError(f"HTTP {resp.status_code} for {method} {url}", response=resp)
                resp.close()
            if attempt == self.max_retries:
                break
            delay = self._backoff(attempt, retry_after)
            log.warning("retry %d/%d in %.0fs: %s", attempt + 1, self.max_retries, delay, last_error)
            self._sleep(delay)
        assert last_error is not None
        raise last_error

    def get(self, url: str, **kwargs) -> requests.Response:
        return self.request("GET", url, **kwargs)

    def head(self, url: str, **kwargs) -> requests.Response:
        kwargs.setdefault("allow_redirects", True)
        return self.request("HEAD", url, **kwargs)
