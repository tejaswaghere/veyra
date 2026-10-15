"""Broad filter, health bookkeeping, failure isolation and the dry-run CLI (HANDOFF §5, §6, §13)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar

import httpx
import pytest
import respx

from tests.adapters.conftest import recorded
from tests.unit.config.conftest import CONFIG_DIR
from veyra.cli import main
from veyra.clock import FixedClock
from veyra.config import VeyraConfig, load_config
from veyra.dedupe import select_new
from veyra.digest.render import health_line, render_digest
from veyra.health import empty, finalize, load_health, save_health
from veyra.http import HttpClient
from veyra.models import Completeness, DatePrecision, RawPosting
from veyra.runner import run_sources, sent_today
from veyra.sources import broad_filter
from veyra.sources.base import ProbeRequest, SourceAdapter, SourceError
from veyra.sources.registry import build_adapters
from veyra.store.jsonl_store import JobStore

NOW = datetime(2026, 9, 24, 1, 47, tzinfo=UTC)
JD = "Freshers welcome. Python, SQL, machine learning, pandas, numpy."


@pytest.fixture(scope="module")
def cfg() -> VeyraConfig:
    return load_config(CONFIG_DIR)


@pytest.fixture
def http(cfg: VeyraConfig):
    with HttpClient(cfg.sources.http, sleep=lambda s: None) as c:
        yield c


def raw(n: int = 1, **kw) -> RawPosting:
    base = dict(
        source="fake:acme", source_job_id=str(n), title="Machine Learning Engineer", company_name="Acme",
        company_id=None, locations_raw=("Pune",), url=f"https://acme.example/jobs/{n}", apply_url=None,
        description_text=JD, description_is_partial=False, published_at=NOW - timedelta(hours=3),
        published_precision=DatePrecision.EXACT, posted_relative_text=None, salary_raw=None,
        employment_type=None, remote_hint=None, requisition_id=None, retrieved_at=NOW,
    )  # fmt: skip
    base.update(kw)
    return RawPosting(**base)


class FakeAdapter(SourceAdapter):
    kind = "fake"
    completeness: ClassVar[Completeness] = Completeness.FULL

    def __init__(self, http, postings=(), *, name: str = "acme", fail: Exception | None = None, budget=None):
        super().__init__(None, None, http, FixedClock(NOW))  # type: ignore[arg-type]
        self._postings, self._name, self._fail = list(postings), name, fail
        self.enrich_budget, self.enriched = budget, []  # type: ignore[misc]

    @property
    def name(self) -> str:
        return f"fake:{self._name}"

    def probe_requests(self) -> list[ProbeRequest]:
        return []

    def list_postings(self) -> Iterator[RawPosting]:
        if self._fail:
            raise self._fail
        yield from self._postings

    def enrich(self, p: RawPosting) -> RawPosting:
        self.enriched.append(p.source_job_id)
        if p.source_job_id == "boom":
            raise RuntimeError("detail page 500")
        return p


# ── broad filter ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("locations", "title", "keep"),
    [
        (("Pune",), "Machine Learning Engineer", True),
        (("Remote - India",), "Python Developer", True),
        (("Remote",), "Data Analyst", True),  # unscoped remote
        ((), "Software Engineer", True),  # unknown location
        (("Sydney",), "Software Engineer", True),  # unrecognised place = unknown, not foreign
        (("New York, United States",), "Machine Learning Engineer", False),
        (("London, GB",), "Machine Learning Engineer", False),  # ISO code suffix → foreign
        (("Hamburg, DE",), "Machine Learning Engineer", False),  # Germany, not Delaware – still foreign
        (("Austin, TX", "Pune, India"), "Machine Learning Engineer", True),
        (("Pune",), "Account Executive", False),  # no role tier
        (("Pune",), "Associate Engineer", True),  # ambiguous tier counts
        (("Pune",), "Apprentice Hiring for 2026- 2027", True),  # programme title: ambiguous
        (("Pune",), "Summer Internship", False),  # 'intern' is not a programme word
    ],
)
def test_broad_filter(cfg: VeyraConfig, locations, title, keep) -> None:
    assert broad_filter.passes(raw(locations_raw=locations, title=title), cfg) is keep


# ── health ────────────────────────────────────────────────────────────────────


def test_health_history_and_warn_zero() -> None:
    prev = None
    for retrieved in (10, 12, 9):
        h = empty("x")
        h.retrieved = retrieved
        prev = finalize(h, prev, now=NOW)
    assert (prev.status, prev.recent_retrieved, prev.last_success_at) == ("ok", [10, 12, 9], NOW)

    zero = finalize(empty("x"), prev, now=NOW)
    assert zero.status == "warn_zero" and zero.recent_retrieved == [10, 12, 9, 0]

    failed = empty("x")
    failed.status = "failed"
    f1 = finalize(failed, zero, now=NOW + timedelta(days=1))
    f2 = finalize(failed, f1, now=NOW + timedelta(days=2))
    assert (f2.consecutive_failures, f2.last_success_at, f2.recent_retrieved) == (2, NOW, [10, 12, 9, 0])
    assert finalize(empty("x"), None, now=NOW).status == "ok"  # no history → no anomaly


def test_recent_retrieved_keeps_last_7() -> None:
    prev = None
    for n in range(10):
        h = empty("x")
        h.retrieved = n
        prev = finalize(h, prev, now=NOW)
    assert prev.recent_retrieved == [3, 4, 5, 6, 7, 8, 9]


def test_health_round_trip(tmp_path: Path) -> None:
    h = finalize(empty("greenhouse:pubmatic"), None, now=NOW)
    save_health(tmp_path, {h.source: h})
    assert load_health(tmp_path) == {h.source: h}
    assert load_health(tmp_path / "missing") == {}


# ── runner: isolation, partial, budget, closures ──────────────────────────────


def test_failing_adapter_does_not_stop_the_run(cfg: VeyraConfig, http) -> None:
    good = FakeAdapter(http, [raw(1)], name="good")
    bad = FakeAdapter(http, fail=SourceError("GET https://x.example/jobs: HTTP 503"), name="bad")
    crash = FakeAdapter(http, fail=KeyError("jobs"), name="crash")
    prev_bad = finalize(empty("fake:bad"), None, now=NOW - timedelta(days=1))
    prev_bad.status, prev_bad.consecutive_failures = "failed", 1

    store = JobStore()
    report = run_sources(
        [bad, good, crash], store, cfg, clock=FixedClock(NOW), previous_health={"fake:bad": prev_bad}
    )
    health = {h.source: h for h in report.health}
    assert health["fake:good"].status == "ok" and health["fake:good"].new == 1
    assert (health["fake:bad"].status, health["fake:bad"].consecutive_failures) == ("failed", 2)
    assert health["fake:crash"].status == "failed" and "KeyError" in health["fake:crash"].last_error
    assert len(store) == 1

    (text,) = render_digest(select_new(store).shown, report.health, cfg, now=NOW, eligible=1, attached=False)
    assert "<b>Machine Learning Engineer</b> — Acme — Pune" in text
    assert "⚠ fake:bad failed 2× (HTTP 503)" in text and "⚠ fake:crash failed (KeyError)" in text
    assert "Sources 1/3 OK" in text


def test_counts_filter_enrich_budget_and_partial(cfg: VeyraConfig, http) -> None:
    postings = [raw(1), raw(2, source_job_id="boom"), raw(3, title="Account Executive"),
                raw(4, locations_raw=("London, United Kingdom",)), raw(5)]  # fmt: skip
    adapter = FakeAdapter(http, postings, budget=2)
    report = run_sources([adapter], JobStore(), cfg, clock=FixedClock(NOW))
    (h,) = report.health
    assert (h.retrieved, h.passed_broad_filter, h.enriched, h.eligible, h.new) == (5, 3, 2, 3, 3)
    assert adapter.enriched == ["1", "boom"]  # budget 2; the failed detail fetch keeps the list posting
    assert h.status == "partial" and report.notes["fake:acme"]
    assert "⚠ fake:acme partial" in health_line(report.health)


def test_enrich_budget_goes_to_newest_and_skips_stored_jds(cfg: VeyraConfig, http) -> None:
    ages = {"1": 10, "2": 1, "3": 5, "4": 30}
    postings = [raw(int(n), source_job_id=n, published_at=NOW - timedelta(hours=h)) for n, h in ages.items()]
    first = FakeAdapter(http, postings, budget=2)
    store = JobStore()
    run_sources([first], store, cfg, clock=FixedClock(NOW))
    assert first.enriched == ["2", "3"]  # the two newest
    assert any("enriched 2 of 4" in n for n in first.notes)

    again = FakeAdapter(http, postings, budget=4)
    run_sources([again], store, cfg, clock=FixedClock(NOW + timedelta(days=1)))
    assert again.enriched == []  # every stored record already has a JD: no detail refetch


def test_enrich_budget_goes_to_early_career_titles_first(cfg: VeyraConfig, http) -> None:
    postings = [
        raw(1, source_job_id="new", published_at=NOW - timedelta(hours=1)),
        raw(2, source_job_id="grad", title="Graduate Engineer Trainee", published_at=NOW - timedelta(days=9)),
        raw(3, source_job_id="mid", published_at=NOW - timedelta(hours=5)),
        raw(
            4, source_job_id="intl", title="International Data Engineer", published_at=NOW - timedelta(days=9)
        ),
    ]
    adapter = FakeAdapter(http, postings, budget=2)
    run_sources([adapter], JobStore(), cfg, clock=FixedClock(NOW))
    assert adapter.enriched == ["grad", "new"]  # 'intern' inside 'International' is not a programme word


def test_parallel_fetch_keeps_adapter_order(cfg: VeyraConfig, http) -> None:
    adapters = [FakeAdapter(http, [raw(n, source=f"fake:s{n}")], name=f"s{n}") for n in range(6)]
    store = JobStore()
    report = run_sources(adapters, store, cfg, clock=FixedClock(NOW), parallel=4)
    assert [h.source for h in report.health] == [f"fake:s{n}" for n in range(6)]
    assert [i.record.sources[0].source for i in report.ingested] == [f"fake:s{n}" for n in range(6)]


def test_closures_only_from_full_ok_sources(cfg: VeyraConfig, http) -> None:
    store = JobStore()
    run_sources([FakeAdapter(http, [raw(1), raw(2)])], store, cfg, clock=FixedClock(NOW))
    gone = next(r for r in store if r.sources[0].source_job_id == "2")

    class SearchAdapter(FakeAdapter):
        completeness = Completeness.SEARCH

    for day in range(1, 4):  # a search-mode source never implies closure
        run_sources([SearchAdapter(http, [raw(1)])], store, cfg, clock=FixedClock(NOW + timedelta(days=day)))
    assert gone.missing_full_runs == 0

    failing = FakeAdapter(http, fail=SourceError("down"))
    run_sources([failing], store, cfg, clock=FixedClock(NOW + timedelta(days=4)))
    assert gone.missing_full_runs == 0

    for day in range(5, 8):
        run_sources([FakeAdapter(http, [raw(1)])], store, cfg, clock=FixedClock(NOW + timedelta(days=day)))
    assert gone.status == "closed_suspected"


def test_registry_filters_and_rejects_unknown(cfg: VeyraConfig, http) -> None:
    clock = FixedClock(NOW)
    names = [a.name for a in build_adapters(cfg, http, clock, only=["greenhouse", "lever", "jibe"])]
    assert names[:5] == [
        "greenhouse:pubmatic",
        "greenhouse:druva",
        "jibe:zs",
        "jibe:avalara",
        "lever:mindtickle",
    ]
    assert {n.split(":")[0] for n in names} == {"greenhouse", "lever", "jibe"}  # + startups (ATS boards)
    assert "ashby:sarvam" in [a.name for a in build_adapters(cfg, http, clock, only=["ashby"])]
    assert [a.name for a in build_adapters(cfg, http, clock, only=["jibe:zs"])] == ["jibe:zs"]
    workday = build_adapters(cfg, http, clock, only=["workday"])
    assert len(workday) == 16 and {a.kind for a in workday} == {"workday"}
    assert [a.name for a in build_adapters(cfg, http, clock, only=["adzuna"])] == ["adzuna"]
    # email alerts: in the daily run (M9), and named alone for probe --record
    assert "email:linkedin" in [a.name for a in build_adapters(cfg, http, clock)]
    assert [a.name for a in build_adapters(cfg, http, clock, only=["email:linkedin"])] == ["email:linkedin"]
    off = cfg.sources.sources.email_alerts.model_copy(update={"enabled": False})
    toggles = cfg.sources.sources.model_copy(update={"email_alerts": off})
    cfg_off = replace(cfg, sources=cfg.sources.model_copy(update={"sources": toggles}))
    assert "email:linkedin" not in [a.name for a in build_adapters(cfg_off, http, clock)]
    assert [a.name for a in build_adapters(cfg_off, http, clock, only=["email:linkedin"])] == [
        "email:linkedin"
    ]
    with pytest.raises(ValueError, match="naukri"):
        build_adapters(cfg, http, clock, only=["naukri"])


# ── acceptance: veyra run --dry-run --sources greenhouse,lever,jibe ───────────


def _mock_all_sources() -> None:
    respx.get("https://boards-api.greenhouse.io/v1/boards/pubmatic/jobs").respond(
        json=recorded("greenhouse", "pubmatic_jobs")
    )
    respx.get("https://boards-api.greenhouse.io/v1/boards/druva/jobs").respond(
        json=recorded("greenhouse", "druva_jobs")
    )
    respx.get("https://api.lever.co/v0/postings/mindtickle").respond(
        json=recorded("lever", "mindtickle_postings")
    )
    for host, stem in (("jobs.zs.com", "zs"), ("careers.avalara.com", "avalara")):
        pages = {"Pune": recorded("jibe", f"{stem}_pune_p1"), "India": recorded("jibe", f"{stem}_india_p1")}

        def handler(request: httpx.Request, pages=pages) -> httpx.Response:
            body = dict(pages[request.url.params["location"]])
            body["totalCount"] = len(body["jobs"])
            return httpx.Response(200, json=body if request.url.params["page"] == "1" else {"jobs": []})

        respx.get(f"https://{host}/api/jobs").mock(side_effect=handler)


@respx.mock
def test_cli_dry_run_prints_a_digest_and_writes_nothing(tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.setattr("veyra.http.time.sleep", lambda s: None)
    _mock_all_sources()
    state = tmp_path / "state"
    sources = "greenhouse:pubmatic,greenhouse:druva,lever:mindtickle,jibe:zs,jibe:avalara"
    code = main(["--config-dir", str(CONFIG_DIR), "run", "--dry-run", "--sources", sources,
                 "--state-dir", str(state)])  # fmt: skip
    out = capsys.readouterr().out
    assert code == 0
    assert out.startswith("----- message 1/")
    assert "<b>Veyra · Morning Radar</b>" in out
    assert "Sources 5/5 OK" in out
    assert '<a href="https://' in out and "attachment veyra.csv" in out
    assert "Source health" in out
    assert not state.exists()  # a dry run never writes state


def test_cli_run_needs_telegram_credentials(capsys, monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # no .env here
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert main(["--config-dir", str(CONFIG_DIR), "run"]) == 2
    err = capsys.readouterr().err
    assert "TELEGRAM_BOT_TOKEN" in err and "--dry-run" in err


# ── --once-per-day (two daily triggers, one digest) ───────────────────────────


def _runs(state: Path, *runs: dict) -> None:
    state.mkdir(parents=True, exist_ok=True)
    with (state / "runs.jsonl").open("w", encoding="utf-8") as fh:
        for r in runs:
            fh.write(json.dumps(r) + "\n")


def test_sent_today_uses_the_digest_timezone(cfg: VeyraConfig, tmp_path: Path) -> None:
    now = datetime(2026, 10, 3, 7, 30, tzinfo=UTC)  # 13:00 IST, when the late GitHub cron fires
    _runs(tmp_path, {"run_at": "2026-10-02T18:00:00+00:00", "sent": True})  # 23:30 IST yesterday
    assert sent_today(tmp_path, cfg, now=now) is None
    _runs(tmp_path, {"run_at": "2026-10-02T18:00:00+00:00", "sent": True},
          {"run_at": "2026-10-02T20:00:00+00:00", "sent": True})  # fmt: skip  # 01:30 IST today
    at = sent_today(tmp_path, cfg, now=now)
    assert at is not None and f"{at:%Y-%m-%d %H:%M}" == "2026-10-03 01:30"


def test_sent_today_ignores_failed_sends_and_missing_state(cfg: VeyraConfig, tmp_path: Path) -> None:
    now = datetime(2026, 10, 3, 7, 30, tzinfo=UTC)
    assert sent_today(tmp_path / "none", cfg, now=now) is None
    _runs(tmp_path, {"run_at": "2026-10-03T01:47:00+00:00", "sent": False})  # Telegram failed → retry later
    assert sent_today(tmp_path, cfg, now=now) is None


def test_cli_once_per_day_skips_before_fetching(capsys, monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # no .env: a skip must not even need Telegram credentials
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    state = tmp_path / "state"
    _runs(state, {"run_at": datetime.now(UTC).isoformat(), "sent": True})
    args = ["--config-dir", str(CONFIG_DIR), "run", "--state-dir", str(state)]
    assert main([*args, "--once-per-day"]) == 0
    assert "already sent" in capsys.readouterr().out
    assert main(args) == 2  # without the flag it proceeds (and stops at the missing credentials)
