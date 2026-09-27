"""Polite HTTP client for source adapters (HANDOFF §5 runner contract, §15 rule 8).

- at least `per_host_min_interval_seconds` between requests to the same host
- timeouts; retries on connect/timeout errors, 5xx and 429 (honouring `Retry-After`, capped)
- an honest User-Agent
- never logs or raises with query strings (they can carry API keys): errors show scheme://host/path only

Thread-safe: the runner fetches different sources in parallel. Per-host spacing is reserved under a lock,
so two adapters on one host (e.g. two Greenhouse boards) still keep the minimum interval. Error counts are
also kept per thread, so each source's health reports only its own errors.
"""

from __future__ import annotations

import email.utils
import re
import ssl
import threading
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from functools import cache
from typing import Any
from urllib.parse import urlsplit

import httpx

from veyra.config.models import HttpCfg

MAX_RETRY_AFTER_SECONDS = 120.0
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


@cache
def _ssl_context() -> ssl.SSLContext:
    """Built once per process: creating a context per client costs ~0.2 s on Windows."""
    return httpx.create_ssl_context()


_BOT_TOKEN_PATH = re.compile(r"/bot[^/]+")


def redact(url: str) -> str:
    """scheme://host/path – no query string, no fragment, no userinfo, and a Telegram `/bot<token>` path
    segment masked."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    return f"{parts.scheme}://{host}{_BOT_TOKEN_PATH.sub('/bot***', parts.path)}"


class HttpError(Exception):
    """A request that failed after retries. `status` is None for connection/timeout errors."""

    def __init__(self, method: str, url: str, status: int | None, detail: str = ""):
        self.method, self.url, self.status = method, redact(url), status
        what = f"HTTP {status}" if status is not None else "connection error"
        super().__init__(f"{method} {self.url}: {what}" + (f" ({detail})" if detail else ""))


def retry_after_seconds(value: str | None, now: datetime) -> float | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        at = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return max(0.0, (at - now).total_seconds())


class HttpClient:
    def __init__(
        self,
        cfg: HttpCfg,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] | None = None,
        monotonic: Callable[[], float] | None = None,
        wall_clock: Callable[[], datetime] | None = None,
    ):
        self.cfg = cfg
        self._sleep = sleep or time.sleep
        self._monotonic = monotonic or time.monotonic
        self._wall_clock = wall_clock or (lambda: datetime.now(UTC))
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()
        self._local = threading.local()
        self._group_until: dict[str, float] = {}
        self._group_backoff_used: set[str] = set()
        self._client = httpx.Client(
            headers={"User-Agent": cfg.user_agent, "Accept": "application/json"},
            timeout=cfg.timeout_seconds,
            follow_redirects=True,
            verify=_ssl_context(),
            transport=transport,
        )
        self.requests = 0  # sent, including retries
        self.errors = 0  # retried or failed attempts

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self._sleep(seconds)

    def _wait_for_host(self, host: str) -> None:
        with self._lock:  # reserve the next slot for this host, then sleep outside the lock
            now = self._monotonic()
            last = self._last.get(host)
            slot = now if last is None else max(now, last + self.cfg.per_host_min_interval_seconds)
            self._last[host] = slot
        self.sleep(slot - now)

    def _count_error(self) -> None:
        with self._lock:
            self.errors += 1
        self._local.errors = self.thread_errors() + 1

    def thread_errors(self) -> int:
        """Errors counted on the calling thread (one source runs on one thread at a time)."""
        return getattr(self._local, "errors", 0)

    # a shared pause for a group of hosts (Workday's global 429 backoff, §6)

    def hold_group(self, group: str, seconds: float) -> bool:
        """Pause every request of `group` for `seconds`. Only the first call per client (= per run) takes
        effect and returns True; later calls return False (the caller then gives up on that source)."""
        with self._lock:
            if group in self._group_backoff_used:
                return False
            self._group_backoff_used.add(group)
            self._group_until[group] = self._monotonic() + seconds
        return True

    def wait_group(self, group: str) -> None:
        with self._lock:
            wait = self._group_until.get(group, 0.0) - self._monotonic()
        self.sleep(wait)

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        data: Mapping[str, Any] | None = None,
        files: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        retry_429: bool = True,
    ) -> httpx.Response:
        """Send with politeness + retries. Returns the final response for any non-retryable status
        (callers decide what 4xx means); raises HttpError when retries are exhausted.

        `retry_429=False` hands a 429 straight back, for callers with their own policy (Workday)."""
        host = urlsplit(url).netloc.lower()
        attempts = self.cfg.max_retries + 1
        for attempt in range(attempts):
            self._wait_for_host(host)
            with self._lock:
                self.requests += 1
            try:
                resp = self._client.request(
                    method, url, params=params, json=json, data=data, files=files, headers=headers
                )
            except httpx.TransportError as e:
                self._count_error()
                if attempt + 1 < attempts:
                    self.sleep(2.0**attempt)
                    continue
                raise HttpError(method, url, None, type(e).__name__) from None
            if resp.status_code not in RETRY_STATUSES:
                return resp
            self._count_error()
            if resp.status_code == 429 and not retry_429:
                return resp
            if attempt + 1 >= attempts:
                raise HttpError(method, url, resp.status_code)
            delay = retry_after_seconds(resp.headers.get("Retry-After"), self._wall_clock())
            self.sleep(min(MAX_RETRY_AFTER_SECONDS, delay if delay is not None else 2.0**attempt))
        raise AssertionError("unreachable")

    def get_json(self, url: str, *, params: Mapping[str, Any] | None = None) -> Any:
        return self._json("GET", url, params=params)

    def post_json(self, url: str, body: Any, *, params: Mapping[str, Any] | None = None) -> Any:
        return self._json("POST", url, params=params, json=body)

    def _json(self, method: str, url: str, **kw: Any) -> Any:
        resp = self.request(method, url, **kw)
        if resp.status_code >= 400:
            raise HttpError(method, url, resp.status_code)
        try:
            return resp.json()
        except ValueError:
            raise HttpError(method, url, resp.status_code, "response is not JSON") from None
