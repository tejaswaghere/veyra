"""The applications log `data/applications.yaml` (HANDOFF §4) and its funnel (§12 weekly, §14 M10).

Each entry records one status of one job; a job's *current* status is its latest entry (by date, then file
order). The funnel counts how far each job got: saved → applied → oa → interview → offer, plus rejected
and ignored (with reasons). `ignored` becomes `skipped` in M11 (docs/HANDOFF.md §4).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

STATUSES = ("saved", "applied", "oa", "interview", "offer", "rejected", "ignored")
STAGES = ("applied", "oa", "interview", "offer")  # reached-at-least counts, in order
IGNORED_REASONS = ("not_relevant", "location", "seniority", "company", "other")
V1_APPLICATIONS = 10  # HANDOFF §14 "Definition of V1 done"


class ApplicationsError(ValueError):
    pass


@dataclass(frozen=True)
class Application:
    job: str
    status: str
    date: date
    ignored_reason: str | None = None
    note: str | None = None


def load_applications(path: Path | str) -> list[Application]:
    p = Path(path)
    if not p.exists():
        return []
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or []
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        line = f" line {mark.line + 1}" if mark is not None else ""
        raise ApplicationsError(
            f"{p.name}{line}: not valid YAML ({getattr(e, 'problem', None) or e})"
        ) from None
    except ValueError as e:  # e.g. an impossible date such as 2026-13-01, read by YAML as a timestamp
        raise ApplicationsError(f"{p.name}: {e} (dates are YYYY-MM-DD)") from None
    if not isinstance(data, list):
        raise ApplicationsError(f"{p.name}: expected a list of entries")
    out = []
    for i, e in enumerate(data, 1):
        where = f"{p.name} entry {i}"
        if not isinstance(e, dict) or not {"job", "status", "date"} <= set(e):
            raise ApplicationsError(f"{where}: needs job, status and date")
        unknown = set(e) - {"job", "status", "date", "ignored_reason", "note"}
        if unknown:
            raise ApplicationsError(f"{where}: unknown keys {sorted(unknown)}")
        if e["status"] not in STATUSES:
            raise ApplicationsError(f"{where}: status must be one of {', '.join(STATUSES)}")
        reason = e.get("ignored_reason")
        if reason is not None and reason not in IGNORED_REASONS:
            raise ApplicationsError(f"{where}: ignored_reason must be one of {', '.join(IGNORED_REASONS)}")
        try:
            d = e["date"] if isinstance(e["date"], date) else date.fromisoformat(str(e["date"]))
        except ValueError:
            raise ApplicationsError(f"{where}: date must be YYYY-MM-DD, got {e['date']!r}") from None
        out.append(Application(str(e["job"]), e["status"], d, reason, e.get("note")))
    return out


@dataclass(frozen=True)
class Funnel:
    jobs: int  # distinct jobs in the log
    current: dict[str, int]  # latest status → jobs
    reached: dict[str, int]  # stage → jobs that reached it or a later stage
    ignored_reasons: dict[str, int]
    applied_from_veyra: int  # applied (or further) to a job Veyra knows about
    unknown_ids: list[str]  # ids not found in the state (typos, or jobs from elsewhere)


def funnel(apps: Sequence[Application], known: Callable[[str], bool] = lambda _: True) -> Funnel:
    latest: dict[str, Application] = {}
    history: dict[str, set[str]] = {}
    for a in sorted(enumerate(apps), key=lambda t: (t[1].date, t[0])):
        latest[a[1].job] = a[1]
        history.setdefault(a[1].job, set()).add(a[1].status)
    reached = {}
    for i, stage in enumerate(STAGES):
        later = set(STAGES[i:])
        reached[stage] = sum(1 for h in history.values() if h & later)
    applied = {job for job, h in history.items() if h & set(STAGES)}
    return Funnel(
        jobs=len(latest),
        current=dict(Counter(a.status for a in latest.values())),
        reached=reached,
        ignored_reasons=dict(
            Counter(a.ignored_reason or "other" for a in latest.values() if a.status == "ignored")
        ),
        applied_from_veyra=sum(1 for job in applied if known(job)),
        unknown_ids=sorted(job for job in latest if not known(job)),
    )


def funnel_lines(f: Funnel) -> list[str]:
    if not f.jobs:
        return ["Applications: none logged yet (data/applications.yaml)."]
    stages = " → ".join(f"{s} {f.reached[s]}" for s in STAGES)
    lines = [f"Applications: {f.jobs} jobs logged · {stages} · rejected {f.current.get('rejected', 0)}"]
    if f.current.get("saved"):
        lines.append(f"  saved, not applied yet: {f.current['saved']}")
    if f.ignored_reasons:
        reasons = ", ".join(f"{k} {v}" for k, v in sorted(f.ignored_reasons.items(), key=lambda kv: -kv[1]))
        lines.append(f"  ignored: {sum(f.ignored_reasons.values())} ({reasons})")
    lines.append(
        f"  V1 goal: {min(f.applied_from_veyra, V1_APPLICATIONS)}/{V1_APPLICATIONS} "
        "applications to Veyra jobs"
    )
    if f.unknown_ids:
        lines.append(f"  ⚠ ids not in Veyra's state: {', '.join(f.unknown_ids[:5])}")
    return lines
