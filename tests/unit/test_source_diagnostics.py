"""Exercise diagnostics without contacting a real source."""

from dataclasses import replace
from datetime import timedelta

import pytest

from source_diagnostics import summarize
from tests.unit.test_runner import NOW, FakeAdapter, raw
from veyra.clock import FixedClock
from veyra.config import load_config
from veyra.health import empty, finalize
from veyra.http import HttpClient
from veyra.runner import finish, health_table, run_sources
from veyra.sources.base import SourceError
from veyra.store.jsonl_store import JobStore, read_runs


def test_partial_and_warn_are_not_success():
    prev = finalize(empty("source"), None, now=NOW)
    for status in ("partial", "warn_zero", "failed", "skipped"):
        prev = finalize(replace(empty("source"), status=status), prev, now=NOW + timedelta(days=1))
        assert prev.last_success_at == NOW
    assert finalize(replace(empty("source"), status="partial"), None, now=NOW).last_success_at is None


def test_window_and_streak_use_different_denominators():
    def run(status, **extra):
        row = {"status": status, "retrieved": 0, **extra}
        return {"run_at": NOW.isoformat(), "sources": {"board": row}}

    runs = [run("ok"), run("partial"), run("skipped"), run("partial", issue="SENSITIVE")]
    s = summarize(runs, "board", 2)
    assert s.last_ok == NOW and s.zero_partial_streak == 2
    assert s.counts == {"skipped": 1, "partial": 1}
    assert s.latest_issue is None and s.measured == 0
    assert summarize([*runs, run("partial", retrieved=3)], "board", 2).zero_partial_streak == 0


@pytest.mark.parametrize("status", [401, 403, 429])
def test_denial_stops_detail_calls_and_retains_listings(tmp_path, status):
    cfg = load_config("config")
    store = JobStore()

    class Adapter(FakeAdapter):
        def enrich(self, p):
            self.enriched.append(p.source_job_id)
            if len(self.enriched) == 1:
                return replace(p, description_text="Python")
            raise SourceError(f"GET SENSITIVE: HTTP {status}")

    with HttpClient(cfg.sources.http) as http:
        denied = Adapter(http, [raw(n, description_text=None) for n in range(3)], budget=3)
        failed = FakeAdapter(http, name="other", fail=KeyError("SENSITIVE"))
        report = run_sources([denied, failed], store, cfg, clock=FixedClock(NOW))
    assert len(store) == 3 and len(denied.enriched) == 2
    assert report.health[0].status == "partial"
    assert "SENSITIVE" not in health_table(report.health, report.notes)
    finish(report, store, cfg, tmp_path, now=NOW, sent=False, shown=0, duration_s=1)
    for name in ("source_health.json", "runs.jsonl"):
        assert "SENSITIVE" not in (tmp_path / name).read_text(encoding="utf8")
    s = summarize(read_runs(tmp_path), denied.name, 1)
    assert (s.attempts, s.texts, s.latest_issue) == (2, 1, f"detail HTTP {status}")
