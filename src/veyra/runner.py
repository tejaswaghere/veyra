"""One run over the configured sources (HANDOFF §1, §5 runner contract).

Phase 1 – fetch, in parallel across sources (at most `MAX_PARALLEL_SOURCES` threads): list → broad filter →
enrich survivors. Each adapter is isolated: any exception becomes a `failed` health record and the run
continues. The enrich budget goes to early-career titles (graduate, trainee, campus…) first, then to the
newest postings, and a posting whose stored record already has a JD is not fetched again. Phase 1 only
*reads* the store.

Phase 2 – ingest, serially and in adapter order (deterministic): dedupe + evaluation into the store.
Closures are then inferred only from FULL sources whose run was `ok`.

Then `compose()` builds what to send (digest or baseline Backlog, CSV, Sunday weekly) and `finish()` persists
the run whether or not Telegram worked (§11).
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from veyra.clock import Clock
from veyra.config import VeyraConfig
from veyra.dedupe import Ingested, backlog, ingest, select_new
from veyra.digest.csv_export import rows_for, to_csv
from veyra.digest.render import esc, render_backlog, render_digest
from veyra.health import empty, finalize, load_health, save_health
from veyra.models import Completeness, JobRecord, RawPosting, SourceHealth
from veyra.normalize.dates import parse_workday_posted
from veyra.normalize.titles import is_early_career_title
from veyra.reports.applications import ApplicationsError, funnel, load_applications
from veyra.reports.missed import MissedError, check_missed, load_missed
from veyra.reports.weekly import is_weekly_day, render_weekly
from veyra.sources import broad_filter
from veyra.sources.base import SourceAdapter, SourceSkipped, failure_code
from veyra.store.actions import applications_from, missed_from, read_events
from veyra.store.jsonl_store import (
    JobStore,
    append_run,
    archive_stale,
    infer_closures,
    iter_archived,
    read_runs,
    write_jd_day,
)

MAX_PARALLEL_SOURCES = 4  # different hosts; per-host spacing is still enforced by HttpClient


@dataclass
class RunReport:
    started_at: datetime
    baseline: bool
    health: list[SourceHealth] = field(default_factory=list)
    ingested: list[Ingested] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)
    notes: dict[str, list[str]] = field(default_factory=dict)  # per-source, secret-free
    diagnostics: dict[str, dict[str, int | str]] = field(default_factory=dict)

    @property
    def jd_entries(self) -> dict[str, str]:
        """Today's JD archive entries: accept/review jobs whose JD is new or changed."""
        return {i.record.veyra_id: i.jd_text for i in self.ingested if i.jd_text}


@dataclass
class _Fetched:
    health: SourceHealth
    postings: list[RawPosting]
    detail_texts: int


def _posted_at(p: RawPosting) -> datetime | None:
    return p.published_at or parse_workday_posted(p.posted_relative_text, p.retrieved_at).at


def _has_stored_jd(store: JobStore, p: RawPosting) -> bool:
    vid = store.by_source_key.get((p.source, p.source_job_id))
    return bool(vid and store.records[vid].description_hash)


def _fail(health: SourceHealth, e: Exception) -> None:
    health.status = "failed"
    health.last_error = failure_code(e)


def _fetch(adapter: SourceAdapter, store: JobStore, cfg: VeyraConfig) -> _Fetched:
    health = empty(adapter.name)
    started, errors_before = time.perf_counter(), adapter.http.thread_errors()
    postings: list[RawPosting] = []
    detail_texts = 0
    try:
        listed = list(adapter.list_postings())
        if adapter.errors and not adapter.issue:
            adapter.issue = "listing partial"
        health.retrieved = len(listed)
        postings = [p for p in listed if broad_filter.passes(p, cfg)]
        health.passed_broad_filter = len(postings)

        budget = adapter.enrich_budget
        if budget is not None:
            wanted = [i for i, p in enumerate(postings) if not _has_stored_jd(store, p)]
            gates = cfg.rules.gates
            first = sorted(wanted, key=lambda i: (  # graduate/trainee/campus titles first, then newest
                is_early_career_title(postings[i].title, gates),
                _posted_at(postings[i]) or datetime.min.replace(tzinfo=postings[i].retrieved_at.tzinfo),
            ), reverse=True)  # fmt: skip
            for i in first[:budget]:
                if adapter.stop_details:
                    break
                health.enriched += 1
                try:
                    before = postings[i]
                    postings[i] = adapter.enrich(postings[i])
                    if (postings[i].description_text or "").strip() and (
                        postings[i].description_text != before.description_text
                    ):
                        detail_texts += 1
                except Exception as e:  # contract: per-item failure → keep the list-level posting
                    adapter.skip(f"enrich {postings[i].source_job_id}", e)
                    code = failure_code(e)
                    adapter.issue = f"detail {code}"
                    if code in {"HTTP 401", "HTTP 403", "HTTP 429"}:
                        adapter.stop_details = True
            if len(wanted) > budget and not adapter.stop_details:
                adapter.notes.append(f"enriched {budget} of {len(wanted)} new postings (budget)")
    except SourceSkipped as e:  # deliberate: no credentials, budget used up
        health.status, health.last_error = "skipped", failure_code(e)
    except Exception as e:
        _fail(health, e)
        adapter.issue = f"listing {health.last_error}"
    health.duration_s = round(time.perf_counter() - started, 2)
    health.http_errors = adapter.http.thread_errors() - errors_before
    return _Fetched(health, postings, detail_texts)


def _ingest(
    adapter: SourceAdapter, fetched: _Fetched, store: JobStore, cfg: VeyraConfig, *, now: datetime,
    baseline: bool, report: RunReport,
) -> SourceHealth:  # fmt: skip
    health = fetched.health
    if health.status not in ("failed", "skipped"):
        for posting in fetched.postings:
            try:
                result = ingest(store, posting, cfg, now=now, baseline=baseline)
            except Exception as e:
                adapter.skip(f"ingest {posting.source_job_id}", e)
                adapter.issue = adapter.issue or f"ingest {failure_code(e)}"
                continue
            report.ingested.append(result)
            if result.record.last_eval["decision"] != "reject":
                health.eligible += 1
                health.new += int(result.created)
        health.status = "partial" if adapter.errors else "ok"
        if adapter.zero_yield_suspect and health.retrieved == 0:
            health.status = "warn_zero"  # §6: alert emails arrived but no job parsed
    if adapter.notes:
        report.notes[adapter.name] = list(adapter.notes)
    report.diagnostics[adapter.name] = {
        "passed_filter": health.passed_broad_filter,
        "detail_attempts": health.enriched,
        "detail_texts": fetched.detail_texts,
        "http_errors": health.http_errors,
    }
    if adapter.issue:
        report.diagnostics[adapter.name]["issue"] = adapter.issue
    return health


def run_sources(
    adapters: Sequence[SourceAdapter],
    store: JobStore,
    cfg: VeyraConfig,
    *,
    clock: Clock,
    previous_health: dict[str, SourceHealth] | None = None,
    baseline: bool = False,
    parallel: int = MAX_PARALLEL_SOURCES,
) -> RunReport:
    now = clock.now()
    previous_health = previous_health or {}
    report = RunReport(started_at=now, baseline=baseline)
    with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
        fetched = list(pool.map(lambda a: _fetch(a, store, cfg), adapters))
    for adapter, result in zip(adapters, fetched, strict=True):
        current = _ingest(adapter, result, store, cfg, now=now, baseline=baseline, report=report)
        report.health.append(finalize(current, previous_health.get(adapter.name), now=now))

    status = {h.source: h.status for h in report.health}
    full_ok = [a.name for a in adapters if a.completeness == Completeness.FULL and status[a.name] == "ok"]
    report.closed = infer_closures(
        store, full_ok_sources=full_ok, seen={i.record.veyra_id for i in report.ingested}
    )
    return report


def sent_today(state_dir: Path, cfg: VeyraConfig, *, now: datetime) -> datetime | None:
    """When today's digest was sent (local time in the digest timezone), or None. Used by `--once-per-day`
    so a second trigger on the same day (the late GitHub cron after the on-time external one) sends nothing.
    A run whose Telegram send failed doesn't count: the next trigger retries it."""
    tz = ZoneInfo(cfg.rules.digest.timezone)
    today = now.astimezone(tz).date()
    for run in reversed(read_runs(state_dir)):
        at = datetime.fromisoformat(run["run_at"]).astimezone(tz)
        if run.get("sent") and at.date() == today:
            return at
    return None


def health_table(health: Sequence[SourceHealth], notes: dict[str, list[str]] | None = None) -> str:
    """One row per source: what it retrieved, what survived each stage, time and errors."""
    head = ("source", "status", "retr", "filt", "enr", "elig", "new", "secs", "errs")
    rows = [head] + [
        (h.source, h.status, str(h.retrieved), str(h.passed_broad_filter), str(h.enriched), str(h.eligible),
         str(h.new), f"{h.duration_s:.1f}", str(h.http_errors))
        for h in health
    ]  # fmt: skip
    widths = [max(len(r[i]) for r in rows) for i in range(len(head))]

    def fmt(row: Sequence[str]) -> str:  # text columns left-aligned, numbers right-aligned
        return "  ".join(
            c.ljust(w) if i < 2 else c.rjust(w) for i, (c, w) in enumerate(zip(row, widths, strict=True))
        )

    lines = [fmt(r) for r in rows]
    lines.insert(1, "  ".join("-" * w for w in widths))
    for h in health:
        if h.last_error:
            lines.append(f"  {h.source}: {h.last_error}")
        for note in (notes or {}).get(h.source, []):
            lines.append(f"  {h.source}: {note}")
    return "\n".join(lines)


# ── compose what to send, and persist the run ─────────────────────────────────────────────────────────────


@dataclass
class Outgoing:
    messages: list[str]  # the digest (or the baseline Backlog), already split for Telegram
    csv: bytes | None  # the attachment, when enabled and non-empty
    csv_rows: int
    weekly: list[str] | None  # Sundays only
    to_mark: list[JobRecord]  # set notified_at on these once the messages were sent

    @property
    def csv_name(self) -> str:
        return "veyra.csv"


def eligible_records(report: RunReport, *, include_rejected: bool = False) -> list[JobRecord]:
    return rows_for([i.record for i in report.ingested], include_rejected=include_rejected)


def weekly_messages(
    store: JobStore,
    cfg: VeyraConfig,
    *,
    now: datetime,
    state_dir: Path | None,
    data_dir: Path,
    current: RunReport | None = None,
    strict: bool = False,
) -> list[str]:
    """The weekly report from the stored runs (plus this run, not yet logged), data/*.yaml and the Telegram
    commands in state/actions.jsonl.

    A broken data file drops its section and appends a warning message, so the daily run still sends the
    digest; `strict` (the `veyra report weekly` command) raises instead."""
    runs = read_runs(state_dir) if state_dir is not None else []
    if current is not None:
        sources = {h.source: {"status": h.status, "retrieved": h.retrieved} for h in current.health}
        runs = [*runs, {"run_at": current.started_at.isoformat(), "sent": True, "sources": sources}]
    records = list(store)
    known = {r.veyra_id for r in records}
    if state_dir is not None:
        records_all = [*records, *iter_archived(state_dir)]
        known |= {r.veyra_id for r in records_all}
    else:
        records_all = records
    # data/*.yaml are hand-edited: a mistake there drops that part of the report, never the digest
    problems = []
    try:
        entries = load_missed(data_dir / "missed.yaml")
    except MissedError as e:
        if strict:
            raise
        entries, problems = [], [*problems, str(e)]
    try:
        applications = load_applications(data_dir / "applications.yaml")
    except ApplicationsError as e:
        if strict:
            raise
        applications, problems = [], [*problems, str(e)]
    if state_dir is not None:
        events = read_events(state_dir)
        entries, applications = [*entries, *missed_from(events)], [*applications, *applications_from(events)]
    missed = check_missed(entries, records_all, cfg)
    apps = funnel(applications, lambda job: job in known)
    messages = render_weekly(records, runs, cfg, now=now, missed=missed, funnel=apps)
    if problems:
        lines = "\n".join(f"• data/{esc(p)}" for p in problems)
        messages = [*messages, f"⚠️ <b>Weekly report: fix these files</b> (left out above)\n{lines}"]
    return messages


def compose(
    report: RunReport,
    store: JobStore,
    cfg: VeyraConfig,
    *,
    now: datetime,
    include_rejected: bool = False,
    state_dir: Path | None = None,
    data_dir: Path = Path("data"),
) -> Outgoing:
    weekly = None
    if is_weekly_day(now, cfg):
        weekly = weekly_messages(store, cfg, now=now, state_dir=state_dir, data_dir=data_dir, current=report)
    if report.baseline:  # ingest already marked every job notified; send the one-time Backlog instead
        return Outgoing(render_backlog(backlog(store), report.health, cfg, now=now), None, 0, weekly, [])

    selection = select_new(store)
    rows = eligible_records(report, include_rejected=include_rejected)
    eligible = sum(1 for r in rows if r.last_eval.get("decision") != "reject")
    attach = cfg.rules.digest.attach_csv and bool(rows)
    messages = render_digest(selection.shown, report.health, cfg, now=now, eligible=eligible, attached=attach)
    if not selection.shown and not cfg.rules.digest.send_when_empty:
        messages = []
    return Outgoing(
        messages, to_csv(rows, cfg, now=now) if attach else None, len(rows), weekly, selection.to_mark
    )


def finish(
    report: RunReport,
    store: JobStore,
    cfg: VeyraConfig,
    state_dir: Path,
    *,
    now: datetime,
    sent: bool,
    shown: int,
    duration_s: float,
) -> dict:
    """Persist everything, whether or not Telegram worked (§11): archive, jobs, JD archive, health, runs."""
    archived = archive_stale(store, state_dir, now=now)
    store.save(state_dir)
    day = now.astimezone(ZoneInfo(cfg.rules.digest.timezone)).date()
    jd_written = write_jd_day(state_dir, day, report.jd_entries)
    save_health(state_dir, {**load_health(state_dir), **{h.source: h for h in report.health}})
    bands: dict[str, int] = {}
    for i in report.ingested:
        band = i.record.last_eval.get("band", "below")
        bands[band] = bands.get(band, 0) + 1
    summary = {
        "run_at": now.astimezone(ZoneInfo("UTC")).isoformat(),
        "baseline": report.baseline,
        "sent": sent,
        "shown": shown,
        "sources": {
            h.source: {
                "status": h.status,
                "retrieved": h.retrieved,
                "new": h.new,
                **report.diagnostics.get(h.source, {}),
            }
            for h in report.health
        },
        "bands": dict(sorted(bands.items())),
        "duplicates_linked": sum(1 for i in report.ingested if i.created and i.record.probable_duplicate_of),
        "closed_suspected": len(report.closed),
        "archived": len(archived),
        "jd_archived": len(report.jd_entries) if jd_written else 0,
        "duration_s": round(duration_s, 1),
    }
    append_run(state_dir, summary)
    return summary
