"""Polite HTTP client for source adapters (HANDOFF §5 runner contract, §15 rule 8).

- at least `per_host_min_interval_seconds` between requests to the same host
- timeouts; retries on connect/timeout errors, 5xx and 429 (honouring `Retry-After`, capped)
- an honest User-Agent
- never logs or raises with query strings (they can carry API keys): errors show scheme://host/path only
"""

from __future__ import annotations

import email.utils
import ssl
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


def redact(url: str) -> str:
    """scheme://host/path – no query string, no fragment, no userinfo."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    return f"{parts.scheme}://{host}{parts.path}"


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

    def _wait_for_host(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None:
            wait = self.cfg.per_host_min_interval_seconds - (self._monotonic() - last)
            if wait > 0:
                self._sleep(wait)
        self._last[host] = self._monotonic()

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """Send with politeness + retries. Returns the final response for any non-retryable status
        (callers decide what 4xx means); raises HttpError when retries are exhausted."""
        host = urlsplit(url).netloc.lower()
        attempts = self.cfg.max_retries + 1
        for attempt in range(attempts):
            self._wait_for_host(host)
            self.requests += 1
            try:
                resp = self._client.request(method, url, params=params, json=json, headers=headers)
            except httpx.TransportError as e:
                self.errors += 1
                if attempt + 1 < attempts:
                    self._sleep(2.0**attempt)
                    continue
                raise HttpError(method, url, None, type(e).__name__) from None
            if resp.status_code not in RETRY_STATUSES:
                return resp
            self.errors += 1
            if attempt + 1 >= attempts:
                raise HttpError(method, url, resp.status_code)
            delay = retry_after_seconds(resp.headers.get("Retry-After"), self._wall_clock())
            self._sleep(min(MAX_RETRY_AFTER_SECONDS, delay if delay is not None else 2.0**attempt))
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
