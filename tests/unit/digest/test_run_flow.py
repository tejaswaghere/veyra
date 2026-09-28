"""`veyra run` end to end with mocked sources and a mocked Telegram (HANDOFF §11 notification ordering):
send OK → notified + state saved; send fails → nothing notified, state still saved, retried next run;
baseline → one Backlog message, everything marked seen; Sunday → the weekly stub."""

from __future__ import annotations

import gzip
import json
from datetime import timedelta
from pathlib import Path

import pytest
import respx

from tests.unit.config.conftest import CONFIG_DIR
from tests.unit.digest.conftest import NOW
from tests.unit.test_runner import _mock_all_sources
from veyra.cli import main
from veyra.config import VeyraConfig
from veyra.runner import RunReport, compose
from veyra.store.jsonl_store import JobStore

TOKEN = "123456:SECRET-token_value"
TG = f"https://api.telegram.org/bot{TOKEN}"
ARGS = ["--config-dir", str(CONFIG_DIR), "run", "--sources", "greenhouse,lever,jibe"]


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # no stray .env
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "987654")
    monkeypatch.setattr("veyra.http.time.sleep", lambda s: None)


def run(state: Path, *extra: str) -> int:
    return main([*ARGS, "--state-dir", str(state), *extra])


@respx.mock
def test_successful_run_sends_marks_and_saves(tmp_path: Path, capsys) -> None:
    _mock_all_sources()
    msg = respx.post(f"{TG}/sendMessage").respond(json={"ok": True, "result": {}})
    doc = respx.post(f"{TG}/sendDocument").respond(json={"ok": True, "result": {}})
    state = tmp_path / "state"

    assert run(state) == 0
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err
    assert msg.called and doc.call_count == 1
    first = json.loads(msg.calls[0].request.content)["text"]
    assert first.startswith("<b>Veyra · Morning Radar</b>")

    store = JobStore.load(state)
    notified = [r for r in store if r.notified_at is not None]
    assert notified and all(r.last_eval["band"] != "below" for r in notified)
    for name in ("jobs.jsonl", "source_health.json", "runs.jsonl"):
        assert (state / name).exists()
    (summary,) = [
        json.loads(line) for line in (state / "runs.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert summary["sent"] is True and summary["shown"] == len(notified)
    jd_files = list((state / "jd").glob("*.jsonl.gz"))
    assert len(jd_files) == 1 and gzip.decompress(jd_files[0].read_bytes())

    # the next run has nothing new: a heartbeat, no new notifications
    msg.reset()
    assert run(state) == 0
    assert "0 new relevant jobs today" in json.loads(msg.calls[0].request.content)["text"]


@respx.mock
def test_failed_send_leaves_jobs_unnotified_but_saves_state(tmp_path: Path, capsys) -> None:
    _mock_all_sources()
    respx.post(f"{TG}/sendMessage").respond(500)
    state = tmp_path / "state"

    assert run(state) == 1
    err = capsys.readouterr().err
    assert "Telegram send failed" in err and TOKEN not in err
    store = JobStore.load(state)
    assert len(store) > 0 and all(r.notified_at is None for r in store)
    runs = (state / "runs.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(runs[-1])["sent"] is False

    # Telegram is back: the same jobs go out now
    respx.post(f"{TG}/sendMessage").respond(json={"ok": True, "result": {}})
    respx.post(f"{TG}/sendDocument").respond(json={"ok": True, "result": {}})
    assert run(state) == 0
    assert any(r.notified_at is not None for r in JobStore.load(state))


@respx.mock
def test_baseline_sends_backlog_and_marks_everything(tmp_path: Path) -> None:
    _mock_all_sources()
    msg = respx.post(f"{TG}/sendMessage").respond(json={"ok": True, "result": {}})
    doc = respx.post(f"{TG}/sendDocument").respond(json={"ok": True, "result": {}})
    state = tmp_path / "state"

    assert run(state, "--baseline") == 0
    texts = [json.loads(c.request.content)["text"] for c in msg.calls]
    assert texts[0].startswith("<b>Veyra · Backlog</b>") and not doc.called
    store = JobStore.load(state)
    assert all(r.notified_at is not None and r.baseline for r in store)


def test_weekly_stub_only_on_sunday_ist(cfg: VeyraConfig) -> None:
    store = JobStore()
    thursday = compose(RunReport(started_at=NOW, baseline=False), store, cfg, now=NOW)
    assert thursday.weekly is None
    sunday = NOW + timedelta(days=3)  # Sun 27 Sep, 07:17 IST
    out = compose(RunReport(started_at=sunday, baseline=False), store, cfg, now=sunday)
    assert out.weekly and out.weekly[0].startswith("<b>Veyra · Weekly</b>")
    assert out.messages and "0 new relevant jobs today" in out.messages[0]  # heartbeat is always sent


def test_send_when_empty_false_sends_nothing(cfg: VeyraConfig) -> None:
    import dataclasses

    quiet = dataclasses.replace(
        cfg,
        rules=cfg.rules.model_copy(
            update={"digest": cfg.rules.digest.model_copy(update={"send_when_empty": False})}
        ),
    )
    out = compose(RunReport(started_at=NOW, baseline=False), JobStore(), quiet, now=NOW)
    assert out.messages == [] and out.csv is None
