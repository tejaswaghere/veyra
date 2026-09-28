"""The Sunday report (HANDOFF §12 "Weekly", §14 M10): the last 7 days of runs and jobs.

- per source: postings retrieved, distinct jobs seen, jobs *only* that source found, failed runs
- overlap between sources, duplicate rate, stale-on-arrival rate, new jobs by band
- data/missed.yaml recall (with rejection reasons, see reports/missed.py)
- the data/applications.yaml funnel

Pure: store records + run summaries + missed results + funnel in, message strings out.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from veyra.config import VeyraConfig
from veyra.dedupe import source_kind
from veyra.digest.render import Block, esc, split_messages
from veyra.models import JobRecord
from veyra.reports.applications import Funnel, funnel_lines
from veyra.reports.missed import MissedResult, recall_line

WINDOW = timedelta(days=7)
STALE_ON_ARRIVAL = timedelta(hours=168)
BANDS = ("strong", "good", "review", "below")


def is_weekly_day(now: datetime, cfg: VeyraConfig) -> bool:
    return now.astimezone(ZoneInfo(cfg.rules.digest.timezone)).weekday() == 6  # Sunday


def _n(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _pct(n: int, d: int) -> str:
    return f"{n * 100 // d}%" if d else "–"


def render_weekly(
    records: Iterable[JobRecord],
    runs: Sequence[dict],
    cfg: VeyraConfig,
    *,
    now: datetime,
    missed: Sequence[MissedResult] = (),
    funnel: Funnel | None = None,
) -> list[str]:
    since = now - WINDOW
    recs = list(records)
    week = [r for r in recs if r.last_seen_at >= since]
    linked = {r.probable_duplicate_of for r in recs if r.probable_duplicate_of}
    in_pair = {r.veyra_id for r in recs if r.probable_duplicate_of} | linked
    by_id = {r.veyra_id: r for r in recs}

    # runs of the window
    window_runs = [r for r in runs if datetime.fromisoformat(r["run_at"]) >= since]
    sent = sum(1 for r in window_runs if r.get("sent"))
    retrieved: Counter[str] = Counter()
    failed: Counter[str] = Counter()
    for run in window_runs:
        for name, s in run.get("sources", {}).items():
            retrieved[name] += int(s.get("retrieved", 0))
            failed[name] += s.get("status") == "failed"

    # new jobs, stale on arrival
    new = [r for r in recs if r.first_seen_at >= since and not r.baseline]
    bands = Counter(r.last_eval.get("band", "below") for r in new)
    dated = [r for r in new if r.published_at is not None]
    stale = sum(1 for r in dated if r.first_seen_at - r.published_at > STALE_ON_ARRIVAL)

    # duplicates and overlap
    multi = [r for r in week if len({s.source for s in r.sources}) > 1 or r.veyra_id in in_pair]
    overlap: Counter[str] = Counter()
    for r in week:
        kinds = {source_kind(s.source) for s in r.sources}
        if r.probable_duplicate_of and (other := by_id.get(r.probable_duplicate_of)):
            kinds |= {source_kind(s.source) for s in other.sources}
        if len(kinds) > 1:
            overlap["+".join(sorted(kinds))] += 1

    # per source
    names = sorted(set(retrieved) | {s.source for r in week for s in r.sources})
    rows = []
    for name in names:
        jobs = [r for r in week if any(s.source == name and s.last_seen_at >= since for s in r.sources)]
        only = sum(1 for r in jobs if {s.source for s in r.sources} == {name} and r.veyra_id not in in_pair)
        rows.append((name, retrieved[name], len(jobs), only, failed[name]))
    rows.sort(key=lambda t: (-t[2], -t[1], t[0]))

    day = now.astimezone(ZoneInfo(cfg.rules.digest.timezone)).strftime("%d %b")
    head = [
        f"<b>Veyra · Weekly</b> — 7 days to {day}",
        f"{_n(len(window_runs), 'run')} · {_n(sent, 'digest')} sent · {_n(len(new), 'new job')}: "
        + " · ".join(f"{bands.get(b, 0)} {b}" for b in BANDS),
        f"Duplicates {_pct(len(multi), len(week))} of {len(week)} jobs seen · "
        f"stale on arrival {_pct(stale, len(dated))}",
    ]
    if overlap:
        head.append("Overlap: " + " · ".join(f"{esc(k)} {v}" for k, v in overlap.most_common(4)))

    width = max([len("source"), *(len(r[0]) for r in rows)])
    table = [f"{'source':<{width}}  retr  jobs  only  fail"]
    table += [f"{n:<{width}}  {rt:>4}  {j:>4}  {o:>4}  {f or '':>4}" for n, rt, j, o, f in rows]
    if not rows:
        table.append("(no runs in the last 7 days)")
    blocks: list[Block] = [
        "\n".join(head),
        "<b>Sources</b> (retrieved · distinct jobs · only this source · failed runs)\n"
        f"<pre>{esc(chr(10).join(table))}</pre>",
    ]

    missed_lines = [recall_line(missed)]
    for r in missed:
        if r.outcome != "shown":
            who = " — ".join(x for x in (r.entry.title, r.entry.company) if x) or r.entry.url
            missed_lines.append(f"• {r.outcome}: {who}: {r.detail}")
    blocks.append(esc("\n".join(missed_lines[:8])))
    if funnel is not None:
        blocks.append(esc("\n".join(funnel_lines(funnel))))
    return split_messages(blocks)
