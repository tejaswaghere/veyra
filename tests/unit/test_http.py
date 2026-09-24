"""HttpClient: per-host politeness, retries, Retry-After, honest UA, no query strings in errors (§5, §15.8)."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
import respx

from tests.unit.config.conftest import CONFIG_DIR
from veyra.config import load_config
from veyra.http import HttpClient, HttpError, redact, retry_after_seconds

NOW = datetime(2026, 9, 24, 1, 47, tzinfo=UTC)


class FakeTime:
    def __init__(self) -> None:
        self.t, self.sleeps = 100.0, []

    def monotonic(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.sleeps.append(round(s, 3))
        self.t += s


@pytest.fixture
def ft() -> FakeTime:
    return FakeTime()


@pytest.fixture(scope="module")
def http_cfg():
    return load_config(CONFIG_DIR).sources.http


@pytest.fixture
def client(ft: FakeTime, http_cfg):
    with HttpClient(http_cfg, sleep=ft.sleep, monotonic=ft.monotonic, wall_clock=lambda: NOW) as c:
        yield c


@respx.mock
def test_min_interval_per_host_only(client: HttpClient, ft: FakeTime) -> None:
    respx.get(url__regex=r"https://(a|b)\.example/.*").respond(json={})
    client.get_json("https://a.example/1")
    client.get_json("https://b.example/1")  # other host: no wait
    ft.t += 0.25
    client.get_json("https://a.example/2")
    assert ft.sleeps == [0.75]  # 1.0 s minimum between requests to a.example


@respx.mock
def test_sends_honest_user_agent(client: HttpClient) -> None:
    route = respx.get("https://a.example/x").respond(json={})
    client.get_json("https://a.example/x")
    assert route.calls.last.request.headers["User-Agent"].startswith("Veyra/")


@respx.mock
def test_retries_5xx_then_succeeds(client: HttpClient, ft: FakeTime) -> None:
    route = respx.get("https://a.example/x").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json=[1])]
    )
    assert client.get_json("https://a.example/x") == [1]
    assert route.call_count == 2 and client.errors == 1
    assert 1.0 in ft.sleeps  # exponential backoff 2**0


@respx.mock
def test_429_honours_retry_after_capped(client: HttpClient, ft: FakeTime) -> None:
    respx.get("https://a.example/x").mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "900"}), httpx.Response(200, json={})]
    )
    client.get_json("https://a.example/x")
    assert 120.0 in ft.sleeps  # capped


def test_retry_after_http_date() -> None:
    assert retry_after_seconds("Thu, 24 Sep 2026 01:47:30 GMT", NOW) == 30.0
    assert retry_after_seconds("soon", NOW) is None
    assert retry_after_seconds("5", NOW) == 5.0


@respx.mock
def test_gives_up_after_max_retries(client: HttpClient) -> None:
    route = respx.get("https://a.example/x").respond(500)
    with pytest.raises(HttpError) as e:
        client.get_json("https://a.example/x")
    assert e.value.status == 500 and route.call_count == client.cfg.max_retries + 1


@respx.mock
def test_connection_errors_retry_then_raise(client: HttpClient) -> None:
    route = respx.get("https://a.example/x").mock(side_effect=httpx.ConnectError("boom"))
    with pytest.raises(HttpError, match="connection error"):
        client.get_json("https://a.example/x")
    assert route.call_count == client.cfg.max_retries + 1


@respx.mock
def test_4xx_is_not_retried(client: HttpClient) -> None:
    route = respx.get("https://a.example/x").respond(404)
    with pytest.raises(HttpError, match="HTTP 404"):
        client.get_json("https://a.example/x")
    assert route.call_count == 1


@respx.mock
def test_errors_never_contain_query_strings(client: HttpClient) -> None:
    respx.get("https://api.example/search").respond(401)
    with pytest.raises(HttpError) as e:
        client.get_json("https://api.example/search", params={"app_id": "ID123", "app_key": "SECRET"})
    assert "SECRET" not in str(e.value) and "ID123" not in str(e.value)
    assert redact("https://user:pw@h.example/p?k=v#f") == "https://h.example/p"


@respx.mock
def test_non_json_body_is_an_error(client: HttpClient) -> None:
    respx.get("https://a.example/x").respond(200, text="<html>")
    with pytest.raises(HttpError, match="not JSON"):
        client.get_json("https://a.example/x")
