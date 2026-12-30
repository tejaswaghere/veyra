"""Per-source health records (HANDOFF §5 runner contract), persisted in state/source_health.json."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

from veyra.models import SourceHealth

HEALTH_FILE = "source_health.json"
RECENT_RUNS = 7
WARN_ZERO_MEDIAN = 3


def empty(source: str) -> SourceHealth:
    return SourceHealth(source=source, status="ok", retrieved=0, passed_broad_filter=0, enriched=0,
                        eligible=0, new=0, duration_s=0.0, http_errors=0, consecutive_failures=0,
                        last_success_at=None, last_error=None, recent_retrieved=[])  # fmt: skip


def finalize(current: SourceHealth, previous: SourceHealth | None, *, now: datetime) -> SourceHealth:
    """Carry history forward: consecutive failures, last success, the last 7 retrieved counts, and the
    `warn_zero` anomaly (retrieved 0 while the recent median is > 3). A failed run adds no retrieved count;
    a skipped one (deliberately not run) changes no history at all."""
    prev_recent = list(previous.recent_retrieved) if previous else []
    if current.status == "skipped":
        return replace(
            current,
            consecutive_failures=previous.consecutive_failures if previous else 0,
            last_success_at=previous.last_success_at if previous else None,
            recent_retrieved=prev_recent,
        )
    if current.status == "failed":
        return replace(
            current,
            consecutive_failures=(previous.consecutive_failures if previous else 0) + 1,
            last_success_at=previous.last_success_at if previous else None,
            recent_retrieved=prev_recent,
        )
    status = current.status
    if (
        status in ("ok", "partial")
        and current.retrieved == 0
        and prev_recent
        and median(prev_recent) > WARN_ZERO_MEDIAN
    ):
        status = "warn_zero"
    return replace(
        current,
        status=status,
        consecutive_failures=0,
        last_success_at=now if status == "ok" else (previous.last_success_at if previous else None),
        recent_retrieved=[*prev_recent, current.retrieved][-RECENT_RUNS:],
    )


def load_health(state_dir: Path | str) -> dict[str, SourceHealth]:
    path = Path(state_dir) / HEALTH_FILE
    if not path.exists():
        return {}
    out = {}
    for name, d in json.loads(path.read_text(encoding="utf-8")).items():
        d["last_success_at"] = datetime.fromisoformat(d["last_success_at"]) if d["last_success_at"] else None
        out[name] = SourceHealth(**d)
    return out


def save_health(state_dir: Path | str, health: dict[str, SourceHealth]) -> None:
    data = {}
    for name in sorted(health):
        d = asdict(health[name])
        at = health[name].last_success_at
        d["last_success_at"] = at.astimezone(UTC).isoformat() if at else None
        data[name] = d
    path = Path(state_dir) / HEALTH_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
