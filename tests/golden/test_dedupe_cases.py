"""HANDOFF §13 golden cases 9–10: dedupe through the store, across runs, and "notified once"."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
import yaml

from tests.unit.config.conftest import CONFIG_DIR
from veyra.config import VeyraConfig, load_config
from veyra.dedupe import ingest, select_new
from veyra.evaluate.explain import FIXTURE_NOW, posting_from_dict
from veyra.store.jsonl_store import JobStore, deliver

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "jobs"
CASES = ["09_workday_plus_linkedin_email", "10_same_title_different_req_ids"]


@pytest.fixture(scope="module")
def cfg() -> VeyraConfig:
    return load_config(CONFIG_DIR)


def load_runs(stem: str) -> tuple[list[list], dict]:
    data = yaml.safe_load((FIXTURES / f"{stem}.yaml").read_text(encoding="utf-8"))
    runs = []
    for run in data["runs"]:
        now = FIXTURE_NOW + timedelta(hours=run["hours_later"])
        runs.append([(posting_from_dict(p, stem=stem, now=now), now) for p in run["postings"]])
    return runs, data["expected"]


def simulate(runs: list[list], cfg: VeyraConfig, tmp_path: Path) -> tuple[JobStore, int]:
    """Each run: ingest → select → successful send → save → reload (as the scheduled workflow would)."""
    shown_total = 0
    for run in runs:
        store = JobStore.load(tmp_path)
        for raw, now in run:
            ingest(store, raw, cfg, now=now)
        selection = select_new(store)
        shown_total += len(selection.shown)
        assert deliver(selection.to_mark, lambda: None, now=run[-1][1])
        store.save(tmp_path)
    return JobStore.load(tmp_path), shown_total


@pytest.mark.parametrize("stem", CASES)
def test_dedupe_case_across_runs(stem: str, cfg: VeyraConfig, tmp_path: Path) -> None:
    runs, exp = load_runs(stem)
    store, shown_total = simulate(runs, cfg, tmp_path)
    assert len(store) == exp["records"]
    assert any(r.probable_duplicate_of for r in store) == exp["probable_duplicate"]
    assert shown_total == exp["shown_total"]
    assert all(r.notified_at is not None for r in store)


@pytest.mark.parametrize("stem", CASES)
def test_dedupe_case_in_one_run(stem: str, cfg: VeyraConfig, tmp_path: Path) -> None:
    runs, exp = load_runs(stem)
    store, shown_total = simulate([[p for run in runs for p in run]], cfg, tmp_path)
    assert len(store) == exp["records"]
    assert shown_total == exp["shown_total"]


def test_case_9_prefers_the_direct_ats_link(cfg: VeyraConfig, tmp_path: Path) -> None:
    runs, _ = load_runs(CASES[0])
    store = JobStore()
    for raw, now in reversed([p for run in runs for p in run]):  # the email arrives first
        ingest(store, raw, cfg, now=now)
    (shown,) = select_new(store).shown
    assert shown.sources[0].source == "workday:redhat"


def test_case_10_records_keep_their_own_req_ids(cfg: VeyraConfig, tmp_path: Path) -> None:
    runs, _ = load_runs(CASES[1])
    store, _ = simulate(runs, cfg, tmp_path)
    assert sorted(r.req_ids[0] for r in store) == ["R-251001", "R-251044"]
    assert len({r.veyra_id for r in store}) == 2
