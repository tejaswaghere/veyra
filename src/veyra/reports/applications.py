"""The applications log (HANDOFF §4) and its funnel (§12 weekly, §14 M10).

Entries come from `data/applications.yaml` (edited by hand) and, since M11, from Telegram commands stored as
events in `state/actions.jsonl` (see `veyra.actions`). Each entry records one status of one job; a job's
*current* status is its latest entry (by date, then order: the YAML file first, then the events). The funnel
counts how far each job got: saved → applied → oa → interview → offer, plus rejected and skipped (with
reasons). `skipped` was called `ignored` before M11; the YAML file still accepts the old name.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

STATUSES = ("saved", "applied", "oa", "interview", "offer", "rejected", "skipped")
LEGACY_STATUSES = {"ignored": "skipped"}  # pre-M11 name, still accepted in data/applications.yaml
STAGES = ("applied", "oa", "interview", "offer")  # reached-at-least counts, in order
SKIP_REASONS = ("not_relevant", "location", "seniority", "company", "other")
V1_APPLICATIONS = 10  # HANDOFF §14 "Definition of V1 done"


class ApplicationsError(ValueError):
    pass


@dataclass(frozen=True)
class Application:
    job: str
    status: str
    date: date
    reason: str | None = None  # why skipped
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
        unknown = set(e) - {"job", "status", "date", "reason", "ignored_reason", "note"}
        if unknown:
            raise ApplicationsError(f"{where}: unknown keys {sorted(unknown)}")
        status = LEGACY_STATUSES.get(e["status"], e["status"])
        if status not in STATUSES:
            raise ApplicationsError(f"{where}: status must be one of {', '.join(STATUSES)}")
        key = "reason" if "reason" in e else "ignored_reason"  # ignored_reason: the pre-M11 key
        reason = e.get(key)
        if reason is not None and reason not in SKIP_REASONS:
            raise ApplicationsError(f"{where}: {key} must be one of {', '.join(SKIP_REASONS)}")
        try:
            d = e["date"] if isinstance(e["date"], date) else date.fromisoformat(str(e["date"]))
        except ValueError:
            raise ApplicationsError(f"{where}: date must be YYYY-MM-DD, got {e['date']!r}") from None
        out.append(Application(str(e["job"]), status, d, reason, e.get("note")))
    return out


@dataclass(frozen=True)
class Funnel:
    jobs: int  # distinct jobs in the log
    current: dict[str, int]  # latest status → jobs
    reached: dict[str, int]  # stage → jobs that reached it or a later stage
    skip_reasons: dict[str, int]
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
        skip_reasons=dict(Counter(a.reason or "other" for a in latest.values() if a.status == "skipped")),
        applied_from_veyra=sum(1 for job in applied if known(job)),
        unknown_ids=sorted(job for job in latest if not known(job)),
    )


def funnel_lines(f: Funnel) -> list[str]:
    if not f.jobs:
        return ["Applications: none logged yet (/applied in Telegram, or data/applications.yaml)."]
    stages = " → ".join(f"{s} {f.reached[s]}" for s in STAGES)
    lines = [f"Applications: {f.jobs} jobs logged · {stages} · rejected {f.current.get('rejected', 0)}"]
    if f.current.get("saved"):
        lines.append(f"  saved, not applied yet: {f.current['saved']}")
    if f.skip_reasons:
        reasons = ", ".join(f"{k} {v}" for k, v in sorted(f.skip_reasons.items(), key=lambda kv: -kv[1]))
        lines.append(f"  skipped: {sum(f.skip_reasons.values())} ({reasons})")
    lines.append(
        f"  V1 goal: {min(f.applied_from_veyra, V1_APPLICATIONS)}/{V1_APPLICATIONS} "
        "applications to Veyra jobs"
    )
    if f.unknown_ids:
        lines.append(f"  ⚠ ids not in Veyra's state: {', '.join(f.unknown_ids[:5])}")
    return lines
