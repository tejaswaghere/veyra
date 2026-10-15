"""Telegram commands (M11): parsing, undo, /missed, /status, the actions.jsonl events and `veyra telegram-sync`."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import respx

from tests.unit.config.conftest import CONFIG_DIR
from tests.unit.reports.test_reports import SUNDAY, store  # noqa: F401 (pytest fixture)
from veyra.cli import main
from veyra.commands import MENU, MENU_VERSION, Context, handle, sync
from veyra.config import VeyraConfig, load_config
from veyra.digest.telegram import TelegramCredentials, TelegramSender
from veyra.http import HttpClient
from veyra.reports.applications import Application
from veyra.runner import weekly_messages
from veyra.store.actions import (
    Event,
    append_events,
    applications_from,
    effective,
    missed_from,
    read_events,
    read_telegram_state,
)
from veyra.store.jsonl_store import JobStore

IST = ZoneInfo("Asia/Kolkata")
SENT = datetime(2026, 10, 4, 20, 0, tzinfo=UTC)  # 01:30 IST on 5 Oct: the event date is the IST date
TOKEN = "123456:SECRET-token_value"
BASE = f"https://api.telegram.org/bot{TOKEN}"
CHAT = "987654"


@pytest.fixture(scope="module")
def cfg() -> VeyraConfig:
    return load_config(CONFIG_DIR)


@pytest.fixture
def ids(store: JobStore) -> list[str]:  # noqa: F811
    return sorted(store.records)[:3]


def ctx_for(store: JobStore, events=None, yaml_apps=(), check=None) -> Context:  # noqa: F811
    ctx = Context(store.get, [] if events is None else events, list(yaml_apps), IST)
    if check:
        ctx.check = check
    return ctx


# ── handle: the pure part ─────────────────────────────────────────────────────


def test_applied_several_ids_note_and_unknown_id(store: JobStore, ids: list[str]) -> None:  # noqa: F811
    ctx = ctx_for(store)
    bare = ids[1].removeprefix("vy_").upper()  # the prefix is optional, case doesn't matter
    events, reply = handle(7, SENT, f"/Applied@VeyraBot {ids[0]} {bare} vy_0000000000 via referral", ctx)
    assert [(e.job, e.status, e.note, e.date) for e in events] == [
        (ids[0], "applied", "via referral", date(2026, 10, 5)),
        (ids[1], "applied", "via referral", date(2026, 10, 5)),
    ]
    assert reply.count("✓ applied") == 2 and store.get(ids[0]).company_display in reply
    assert "✗ vy_0000000000: not in Veyra's state" in reply  # a typo is reported, never logged
    events, reply = handle(8, SENT, "/applied vy_0000000000", ctx)
    assert events == [] and "not in Veyra's state" in reply and len(ctx.events) == 2


def test_skip_reason_and_tip(store: JobStore, ids: list[str]) -> None:  # noqa: F811
    ctx = ctx_for(store)
    [e], reply = handle(1, SENT, f"/skip {ids[0]} not-relevant too much C++", ctx)
    assert (e.status, e.reason, e.note) == ("skipped", "not_relevant", "too much C++")
    assert "Tip" not in reply
    [e], reply = handle(2, SENT, f"/skip {ids[1]}", ctx)
    assert e.reason is None and "Tip: add a reason" in reply


def test_undo_cancels_the_last_command_then_the_one_before(store: JobStore, ids: list[str]) -> None:  # noqa: F811
    ctx = ctx_for(store)
    handle(1, SENT, f"/saved {ids[0]}", ctx)
    handle(2, SENT, f"/applied {ids[1]} {ids[2]}", ctx)
    _, reply = handle(3, SENT, "/undo", ctx)
    assert reply.startswith("↩ undone: applied") and ids[1] in reply and ids[2] in reply
    assert [e.job for e in effective(ctx.events)] == [ids[0]]
    handle(4, SENT, "/undo", ctx)
    assert effective(ctx.events) == [] and applications_from(ctx.events) == []
    assert handle(5, SENT, "/undo", ctx) == ([], "Nothing to undo.")


def test_missed_reports_what_veyra_saw(store: JobStore) -> None:  # noqa: F811
    ctx = ctx_for(store, check=lambda entry: ("rejected", "SENIORITY: senior"))
    [e], reply = handle(1, SENT, "/missed https://example.com/jobs/1 friend sent it", ctx)
    assert (e.kind, e.url, e.note) == ("missed", "https://example.com/jobs/1", "friend sent it")
    assert "Veyra: <b>rejected</b> — SENIORITY: senior" in reply
    assert [m.url for m in missed_from(ctx.events)] == ["https://example.com/jobs/1"]
    assert handle(2, SENT, "/missed not-a-url", ctx)[0] == []


def test_status_merges_yaml_and_commands(store: JobStore, ids: list[str]) -> None:  # noqa: F811
    yaml_apps = [Application(ids[0], "applied", date(2026, 10, 1))]
    ctx = ctx_for(store, yaml_apps=yaml_apps)
    handle(1, SENT, f"/applied {ids[1]}", ctx)
    _, reply = handle(2, SENT, "/status", ctx)
    assert "Applications: 2 jobs logged" in reply and "V1 goal: 2/10" in reply
    assert f"05 Oct applied: {store.get(ids[1]).title}"[:40] in reply


def test_help_unknown_and_plain_text(store: JobStore) -> None:  # noqa: F811
    ctx = ctx_for(store)
    assert "/applied vy_" in handle(1, SENT, "/help", ctx)[1]
    assert handle(2, SENT, "/start", ctx)[1] == handle(1, SENT, "/help", ctx)[1]
    assert "Unknown command /hired" in handle(3, SENT, "/hired vy_x", ctx)[1]
    assert handle(4, SENT, "thanks!", ctx) == ([], "Send /help for the commands.")
    assert handle(5, SENT, "/applied", ctx)[0] == []


# ── storage ───────────────────────────────────────────────────────────────────


def test_events_roundtrip_append_only(tmp_path: Path) -> None:
    a = Event("status", 1, SENT, date(2026, 10, 5), job="vy_a", status="applied", note="hi")
    b = Event("undo", 2, SENT, date(2026, 10, 5), undoes=1)
    append_events(tmp_path, [a])
    append_events(tmp_path, [b])
    append_events(tmp_path, [])
    assert read_events(tmp_path) == [a, b]
    first = json.loads((tmp_path / "actions.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert first == {"kind": "status", "update_id": 1, "at": "2026-10-04T20:00:00+00:00",
                     "date": "2026-10-05", "job": "vy_a", "status": "applied", "note": "hi"}  # fmt: skip
    assert read_events(tmp_path / "nowhere") == [] and effective([a, b]) == []


# ── sync: Telegram I/O, idempotence, other chats ──────────────────────────────


def update(uid: int, text: str, chat: str = CHAT, mid: int | None = None) -> dict:
    return {"update_id": uid, "message": {"message_id": mid or uid * 10, "date": int(SENT.timestamp()),
                                          "chat": {"id": int(chat)}, "text": text}}  # fmt: skip


@pytest.fixture
def state(tmp_path: Path, store: JobStore) -> Path:  # noqa: F811
    store.save(tmp_path)
    return tmp_path


@respx.mock
def test_sync_applies_saves_then_replies(
    state: Path, cfg: VeyraConfig, ids: list[str], tmp_path: Path
) -> None:
    menu = respx.post(f"{BASE}/setMyCommands").respond(json={"ok": True, "result": True})
    batch = [update(100, f"/applied {ids[0]}"), update(101, "/applied vy_1111111111", chat="555"),
             update(102, f"/skip {ids[1]} location")]  # fmt: skip
    get = respx.post(f"{BASE}/getUpdates").respond(json={"ok": True, "result": batch})
    send = respx.post(f"{BASE}/sendMessage").respond(json={"ok": True, "result": {}})
    data = tmp_path / "data"
    with HttpClient(cfg.sources.http, sleep=lambda s: None) as http:
        sender = TelegramSender(TelegramCredentials(TOKEN, CHAT), http)
        r = sync(sender, cfg, state_dir=state, data_dir=data, now=SENT)
        assert (r.updates, r.handled, r.events, r.other_chats, r.reply_failures) == (3, 2, 2, 1, 0)
        assert json.loads(get.calls[0].request.content).get("offset") is None
        assert [json.loads(c.request.content)["commands"][0]["command"] for c in menu.calls] == [MENU[0][0]]
        bodies = [json.loads(c.request.content) for c in send.calls]
        assert [b["reply_parameters"]["message_id"] for b in bodies] == [1000, 1020]  # never to chat 555
        assert all(b["chat_id"] == CHAT for b in bodies)
        assert [(e.job, e.status, e.reason) for e in read_events(state)] == [
            (ids[0], "applied", None), (ids[1], "skipped", "location")
        ]  # fmt: skip
        assert read_telegram_state(state) == {"offset": 103, "commands": MENU_VERSION}

        # the same updates again (say the state push failed and Telegram still has them): applied once
        (state / "telegram.json").write_text(json.dumps({"commands": MENU_VERSION}), encoding="utf-8")
        r = sync(sender, cfg, state_dir=state, data_dir=data, now=SENT)
        assert (r.handled, r.events) == (0, 0) and len(send.calls) == 2 and len(menu.calls) == 1
        assert len(read_events(state)) == 2

        # the next sync confirms the batch with the new offset and finds nothing new
        get.respond(json={"ok": True, "result": []})
        r = sync(sender, cfg, state_dir=state, data_dir=data, now=SENT)
        assert json.loads(get.calls[-1].request.content)["offset"] == 103 and r.updates == 0

    # everything downstream sees the commands: the weekly funnel (and so the V1 goal) counts them
    weekly = "\n".join(weekly_messages(JobStore.load(state), cfg, now=SUNDAY, state_dir=state, data_dir=data))
    assert "Applications: 2 jobs logged" in weekly and "skipped: 1 (location 1)" in weekly


@respx.mock
def test_cli_telegram_sync(state: Path, tmp_path: Path, monkeypatch, capsys, ids: list[str]) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", CHAT)
    monkeypatch.chdir(tmp_path)  # no .env here
    respx.post(f"{BASE}/setMyCommands").respond(json={"ok": True, "result": True})
    respx.post(f"{BASE}/getUpdates").respond(json={"ok": True, "result": [update(5, f"/oa {ids[0]}")]})
    respx.post(f"{BASE}/sendMessage").respond(400, json={"ok": False, "description": "Bad Request: x"})
    code = main(["--config-dir", str(CONFIG_DIR), "telegram-sync", "--state-dir", str(state),
                 "--data-dir", str(tmp_path / "data")])  # fmt: skip
    out = capsys.readouterr()
    assert code == 0  # a failed reply never loses the command: it is already saved
    assert "1 command(s) handled, 1 event(s) saved, 1 reply failed" in out.out and TOKEN not in out.err
    assert [e.status for e in read_events(state)] == ["oa"]
