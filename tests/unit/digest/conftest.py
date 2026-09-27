"""Deterministic digest inputs: golden-case postings ingested at a fixed time, plus a hand-made health list."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tests.unit.config.conftest import CONFIG_DIR
from veyra.config import VeyraConfig, load_config
from veyra.dedupe import ingest, select_new
from veyra.evaluate.explain import evaluation_fixtures, load_fixture
from veyra.health import empty
from veyra.models import JobRecord, SourceHealth
from veyra.store.jsonl_store import JobStore

NOW = datetime(2026, 9, 24, 1, 47, tzinfo=UTC)  # Thu 24 Sep, 07:17 IST
GOLDEN = Path(__file__).resolve().parents[2] / "fixtures" / "jobs"
SNAPSHOTS = Path(__file__).resolve().parents[2] / "snapshots"


@pytest.fixture(scope="session")
def cfg() -> VeyraConfig:
    return load_config(CONFIG_DIR)


@pytest.fixture
def store(cfg: VeyraConfig) -> JobStore:
    s = JobStore()
    for path in evaluation_fixtures(GOLDEN):
        fx = load_fixture(path)
        ingest(s, fx.raw, cfg, now=fx.now)
    return s


@pytest.fixture
def shown(store: JobStore) -> list[JobRecord]:
    return select_new(store).shown


def health_list() -> list[SourceHealth]:
    ok = empty("greenhouse:pubmatic")
    failed = empty("workday:citi")
    failed.status, failed.consecutive_failures = "failed", 2
    failed.last_error = "SourceError: POST https://citi.wd5.myworkdayjobs.com/wday/cxs/citi/2/jobs: HTTP 429"
    zero = empty("email:linkedin")
    zero.status = "warn_zero"
    return [ok, failed, zero]


def assert_snapshot(name: str, text: str) -> None:
    """Compare with tests/snapshots/<name>.txt. Set VEYRA_UPDATE_SNAPSHOTS=1 to (re)write it after review."""
    path = SNAPSHOTS / f"{name}.txt"
    if os.environ.get("VEYRA_UPDATE_SNAPSHOTS") == "1" or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        if os.environ.get("VEYRA_UPDATE_SNAPSHOTS") != "1":
            pytest.fail(f"snapshot {path.name} was missing and has been written; review it and re-run")
    assert text == path.read_text(encoding="utf-8"), f"snapshot {path.name} differs"
