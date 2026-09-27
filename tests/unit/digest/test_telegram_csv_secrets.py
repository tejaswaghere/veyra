"""Telegram sender (payloads, errors never leak the token), CSV attachment, .env loading."""

from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path

import httpx
import pytest
import respx

from tests.unit.digest.conftest import NOW
from veyra.config import VeyraConfig
from veyra.digest.csv_export import COLUMNS, rows_for, to_csv
from veyra.digest.telegram import TelegramCredentials, TelegramError, TelegramSender
from veyra.http import HttpClient
from veyra.secrets import MissingSecret, load_dotenv, telegram_credentials

TOKEN = "123456:SECRET-token_value"
BASE = f"https://api.telegram.org/bot{TOKEN}"
CREDS = TelegramCredentials(TOKEN, "987654")


@pytest.fixture
def sender(cfg: VeyraConfig):
    with HttpClient(cfg.sources.http, sleep=lambda s: None) as http:
        yield TelegramSender(CREDS, http)


@respx.mock
def test_send_message_payload(sender: TelegramSender) -> None:
    route = respx.post(f"{BASE}/sendMessage").respond(json={"ok": True, "result": {}})
    sender.send_messages(["<b>one</b>", "two"])
    bodies = [json.loads(c.request.content) for c in route.calls]
    assert [b["text"] for b in bodies] == ["<b>one</b>", "two"]
    assert all(b["chat_id"] == "987654" and b["parse_mode"] == "HTML" for b in bodies)
    assert all(b["link_preview_options"] == {"is_disabled": True} for b in bodies)


@respx.mock
def test_send_document_is_multipart_csv(sender: TelegramSender) -> None:
    route = respx.post(f"{BASE}/sendDocument").respond(json={"ok": True, "result": {}})
    sender.send_document("veyra.csv", b"a,b\n1,2\n", caption="2 jobs")
    req = route.calls.last.request
    assert req.headers["content-type"].startswith("multipart/form-data")
    body = req.content.decode("utf-8", "replace")
    assert 'filename="veyra.csv"' in body and "987654" in body and "a,b" in body and "2 jobs" in body


@respx.mock
def test_api_error_uses_telegrams_description(sender: TelegramSender) -> None:
    respx.post(f"{BASE}/sendMessage").respond(
        400, json={"ok": False, "description": "Bad Request: chat not found"}
    )
    with pytest.raises(TelegramError, match="chat not found") as e:
        sender.send_message("x")
    assert TOKEN not in str(e.value)


@respx.mock
def test_transport_errors_never_contain_the_token(sender: TelegramSender) -> None:
    respx.post(f"{BASE}/sendMessage").mock(side_effect=httpx.ConnectError(f"cannot reach {BASE}"))
    with pytest.raises(TelegramError) as e:
        sender.send_message("x")
    assert TOKEN not in str(e.value) and "SECRET" not in repr(e.value)
    respx.post(f"{BASE}/sendDocument").respond(502)
    with pytest.raises(TelegramError) as e2:
        sender.send_document("f.csv", b"x")
    assert TOKEN not in str(e2.value)


def test_credentials_repr_hides_token() -> None:
    assert TOKEN not in repr(CREDS) and "987654" in repr(CREDS)


# ── CSV ───────────────────────────────────────────────────────────────────────


def test_csv_columns_order_and_rejects(store, cfg: VeyraConfig) -> None:
    records = list(store)
    eligible = rows_for(records)
    assert eligible and all(r.last_eval["decision"] != "reject" for r in eligible)
    assert len(rows_for(records, include_rejected=True)) == len(records)

    data = to_csv(eligible, cfg, now=NOW)
    assert data.startswith("﻿".encode())
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    assert tuple(rows[0]) == COLUMNS and len(rows) == len(eligible) + 1
    bands = [r[1] for r in rows[1:]]
    order = {"strong": 0, "good": 1, "review": 2, "below": 3}
    assert bands == sorted(bands, key=order.get)  # digest order
    assert all(r[13].startswith("https://") for r in rows[1:])


# ── secrets ───────────────────────────────────────────────────────────────────


def test_dotenv_loads_without_overriding(tmp_path: Path, monkeypatch) -> None:
    env = tmp_path / ".env"
    env.write_text('# comment\nTELEGRAM_BOT_TOKEN="abc:def"\nexport TELEGRAM_CHAT_ID=42\nEXISTING=from-file\n\nnot a line\n',
                   encoding="utf-8")  # fmt: skip
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("EXISTING", "from-env")
    assert sorted(load_dotenv(env)) == ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]
    assert os.environ["EXISTING"] == "from-env"
    creds = telegram_credentials()
    assert (creds.token, creds.chat_id) == ("abc:def", "42")


def test_missing_credentials(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    with pytest.raises(MissingSecret, match="TELEGRAM_BOT_TOKEN"):
        telegram_credentials()
    assert load_dotenv(tmp_path / "absent.env") == []


# ── veyra telegram-test ───────────────────────────────────────────────────────


@respx.mock
def test_cli_telegram_test_and_find_chat(monkeypatch, tmp_path: Path, capsys) -> None:
    from tests.unit.config.conftest import CONFIG_DIR
    from veyra.cli import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    updates = {
        "ok": True,
        "result": [{"update_id": 1, "message": {"chat": {"id": 987654, "first_name": "Me"}}}],
    }
    respx.post(f"{BASE}/getUpdates").respond(json=updates)
    assert main(["--config-dir", str(CONFIG_DIR), "telegram-test", "--find-chat"]) == 0
    out = capsys.readouterr().out
    assert "TELEGRAM_CHAT_ID=987654" in out and TOKEN not in out

    monkeypatch.setenv("TELEGRAM_CHAT_ID", "987654")
    route = respx.post(f"{BASE}/sendMessage").respond(json={"ok": True, "result": {}})
    assert main(["--config-dir", str(CONFIG_DIR), "telegram-test"]) == 0
    assert "Veyra · test message" in json.loads(route.calls.last.request.content)["text"]
