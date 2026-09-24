"""One run over the configured sources (HANDOFF §1, §5 runner contract).

Phase 1 – fetch, in parallel across sources (at most `MAX_PARALLEL_SOURCES` threads): list → broad filter →
enrich survivors. Each adapter is isolated: any exception becomes a `failed` health record and the run
continues. The enrich budget goes to the newest postings first, and a posting whose stored record already
has a JD is not fetched again. Phase 1 only *reads* the store.

Phase 2 – ingest, serially and in adapter order (deterministic): dedupe + evaluation into the store.
Closures are then inferred only from FULL sources whose run was `ok`.

`preview()` is a plain-text digest for `veyra run --dry-run`; the Telegram renderer arrives in M6.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime

from veyra.clock import Clock
from veyra.config import VeyraConfig
from veyra.dedupe import Ingested, Selection, backlog, digest_order, ingest
from veyra.evaluate.explain import explain_record, render_line
from veyra.health import empty, finalize
from veyra.models import Band, Completeness, JobRecord, RawPosting, SourceHealth
from veyra.normalize.dates import parse_workday_posted
from veyra.sources import broad_filter
from veyra.sources.base import SourceAdapter
from veyra.store.jsonl_store import JobStore, infer_closures

ERROR_MAX_CHARS = 300
MAX_PARALLEL_SOURCES = 4  # different hosts; per-host spacing is still enforced by HttpClient


@dataclass
class RunReport:
    started_at: datetime
    baseline: bool
    health: list[SourceHealth] = field(default_factory=list)
    ingested: list[Ingested] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)
    notes: dict[str, list[str]] = field(default_factory=dict)  # per-source, secret-free

    @property
    def jd_entries(self) -> dict[str, str]:
        """Today's JD archive entries: accept/review jobs whose JD is new or changed."""
        return {i.record.veyra_id: i.jd_text for i in self.ingested if i.jd_text}


@dataclass
class _Fetched:
    health: SourceHealth
    postings: list[RawPosting]


def _posted_at(p: RawPosting) -> datetime | None:
    return p.published_at or parse_workday_posted(p.posted_relative_text, p.retrieved_at).at


def _has_stored_jd(store: JobStore, p: RawPosting) -> bool:
    vid = store.by_source_key.get((p.source, p.source_job_id))
    return bool(vid and store.records[vid].description_hash)


def _fail(health: SourceHealth, e: Exception) -> None:
    health.status = "failed"
    health.last_error = f"{type(e).__name__}: {e}"[:ERROR_MAX_CHARS]


def _fetch(adapter: SourceAdapter, store: JobStore, cfg: VeyraConfig) -> _Fetched:
    health = empty(adapter.name)
    started, errors_before = time.perf_counter(), adapter.http.thread_errors()
    postings: list[RawPosting] = []
    try:
        listed = list(adapter.list_postings())
        health.retrieved = len(listed)
        postings = [p for p in listed if broad_filter.passes(p, cfg)]
        health.passed_broad_filter = len(postings)

        budget = adapter.enrich_budget
        if budget is not None:
            wanted = [i for i, p in enumerate(postings) if not _has_stored_jd(store, p)]
            newest_first = sorted(wanted, key=lambda i: _posted_at(postings[i]) or datetime.min.replace(
                tzinfo=postings[i].retrieved_at.tzinfo), reverse=True)  # fmt: skip
            for i in newest_first[:budget]:
                try:
                    postings[i] = adapter.enrich(postings[i])
                except Exception as e:  # contract: per-item failure → keep the list-level posting
                    adapter.skip(f"enrich {postings[i].source_job_id}", e)
                health.enriched += 1
            if len(wanted) > budget:
                adapter.notes.append(f"enriched {budget} of {len(wanted)} new postings (budget)")
    except Exception as e:
        _fail(health, e)
    health.duration_s = round(time.perf_counter() - started, 2)
    health.http_errors = adapter.http.thread_errors() - errors_before
    return _Fetched(health, postings)


def _ingest(
    adapter: SourceAdapter, fetched: _Fetched, store: JobStore, cfg: VeyraConfig, *, now: datetime,
    baseline: bool, report: RunReport,
) -> SourceHealth:  # fmt: skip
    health = fetched.health
    if health.status != "failed":
        for posting in fetched.postings:
            try:
                result = ingest(store, posting, cfg, now=now, baseline=baseline)
            except Exception as e:
                adapter.skip(f"ingest {posting.source_job_id}", e)
                continue
            report.ingested.append(result)
            if result.record.last_eval["decision"] != "reject":
                health.eligible += 1
                health.new += int(result.created)
        health.status = "partial" if adapter.errors else "ok"
    if adapter.notes:
        report.notes[adapter.name] = list(adapter.notes)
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


# ── dry-run preview (plain text; the Telegram HTML digest is M6) ──────────────────────────────────────────


def health_footer(health: Sequence[SourceHealth]) -> str:
    ok = sum(1 for h in health if h.status == "ok")
    parts = [f"Sources {ok}/{len(health)} OK"]
    for h in health:
        if h.status == "failed":
            times = f" {h.consecutive_failures}×" if h.consecutive_failures > 1 else ""
            parts.append(f"⚠ {h.source} failed{times} ({h.last_error})")
        elif h.status == "warn_zero":
            parts.append(f"⚠ {h.source} 0 retrieved (usually {max(h.recent_retrieved[:-1] or [0])}+)")
        elif h.status == "partial":
            parts.append(f"⚠ {h.source} partial")
    return " · ".join(parts)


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


def _entry(n: int, rec: JobRecord, now: datetime) -> list[str]:
    e = explain_record(rec, now=now)
    salary = rec.last_eval.get("salary_display") or "₹ Not disclosed"
    where = ", ".join(rec.locations[:3]) or "location unknown"
    apply = rec.sources[0].url if rec.sources else rec.canonical_url
    lines = [f"{n}. {rec.title} — {rec.company_display} — {where}",
             f"   Fit {e.fit} · {salary} · {e.freshness.split(' (')[0]} · {rec.veyra_id}"]  # fmt: skip
    if line := render_line(e):
        lines.append(f"   {line}")
    lines.append(f"   Apply: {apply}")
    return lines


def preview(
    report: RunReport, selection: Selection, store: JobStore, cfg: VeyraConfig, *, now: datetime
) -> str:
    if report.baseline:
        top = backlog(store)
        lines = [f"Veyra · Backlog (baseline, dry run) — top {len(top)} open strong/good jobs", ""]
        for n, rec in enumerate(top, 1):
            lines += _entry(n, rec, now)
        return "\n".join([*lines, "", "📊 " + health_footer(report.health)])

    shown = digest_order(selection.shown, cfg)
    by_band = {
        b: [r for r in shown if r.last_eval["band"] == b] for b in (Band.STRONG, Band.GOOD, Band.REVIEW)
    }
    d = cfg.rules.digest
    lines = [f"Veyra · Morning Radar (dry run) — {now:%a %d %b}"]
    if not shown:
        lines.append("0 new relevant jobs today")
    else:
        strong, good, review = (len(by_band[b]) for b in (Band.STRONG, Band.GOOD, Band.REVIEW))
        lines.append(f"{len(shown)} new · {strong} strong · {good} good · {review} to review")
        detailed = [*by_band[Band.STRONG], *by_band[Band.GOOD]][: d.top_n]
        n = 0
        for band, header in ((Band.STRONG, "🔥 Strong matches"), (Band.GOOD, "👍 Good matches")):
            recs = [r for r in detailed if r.last_eval["band"] == band]
            if recs:
                lines += ["", header]
                for rec in recs:
                    n += 1
                    lines += _entry(n, rec, now)
        rest = [r for r in by_band[Band.GOOD] if r not in detailed][: d.compact_good_max]
        for rec in rest:
            n += 1
            lines.append(f"{n}. {rec.title} — {rec.company_display} · Fit {rec.last_eval['fit']}")
        review = by_band[Band.REVIEW][: d.review_max]
        if review:
            lines += ["", f"🔎 Review ({len(by_band[Band.REVIEW])}): "
                      + " · ".join(f"{r.title} — {r.company_display}" for r in review)]  # fmt: skip
    eligible = sum(1 for i in report.ingested if i.record.last_eval["decision"] != "reject")
    lines += [
        "",
        "📊 " + health_footer(report.health),
        f"📎 {eligible} eligible this run (CSV attachment arrives in M6)",
    ]
    return "\n".join(lines)
