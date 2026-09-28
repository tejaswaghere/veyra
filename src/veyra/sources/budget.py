"""Adzuna call budget (HANDOFF §6): `state/adzuna_budget.json`, checked and incremented *before* every call.

Counters roll over per UTC day, ISO week and month. The limits in `sources.yaml` sit below Adzuna's own
(250/day, 1,000/week, 2,500/month), so even a crash between the call and the save can't overrun them.
With `state_dir=None` (dry runs, probes) the counts start from the saved file but are never written.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from veyra.config.models import AdzunaBudget

BUDGET_FILE = "adzuna_budget.json"


class BudgetExhausted(Exception):
    pass


def _periods(now: datetime) -> dict[str, str]:
    year, week, _ = now.isocalendar()
    return {"day": f"{now:%Y-%m-%d}", "week": f"{year}-W{week:02d}", "month": f"{now:%Y-%m}"}


@dataclass
class CallBudget:
    limits: AdzunaBudget
    path: Path | None  # None: read-only (dry run / probe)
    counts: dict[str, dict[str, int]] = field(default_factory=dict)  # period kind -> {period key: calls}

    @classmethod
    def load(cls, limits: AdzunaBudget, state_dir: Path | str | None, *, read_from: Path | str | None = None):
        """`state_dir` is where the budget is saved; `read_from` (default: state_dir) where it is read."""
        path = Path(state_dir) / BUDGET_FILE if state_dir is not None else None
        source = Path(read_from) / BUDGET_FILE if read_from is not None else path
        counts = json.loads(source.read_text(encoding="utf-8")) if source and source.exists() else {}
        return cls(limits, path, counts)

    def used(self, now: datetime) -> dict[str, int]:
        return {kind: self.counts.get(kind, {}).get(key, 0) for kind, key in _periods(now).items()}

    def remaining(self, now: datetime) -> int:
        used = self.used(now)
        caps = {"day": self.limits.per_day, "week": self.limits.per_week, "month": self.limits.per_month}
        return max(0, min(caps[k] - used[k] for k in caps))

    def status(self, now: datetime) -> str:
        used = self.used(now)
        return (f"today {used['day']}/{self.limits.per_day}, week {used['week']}/{self.limits.per_week}, "
                f"month {used['month']}/{self.limits.per_month}")  # fmt: skip

    def spend(self, now: datetime) -> None:
        """Reserve one call, or raise BudgetExhausted. Saved immediately (before the call is made)."""
        if self.remaining(now) <= 0:
            raise BudgetExhausted(f"Adzuna budget used up ({self.status(now)})")
        # keep only the current period of each kind, so the file never grows
        self.counts = {kind: {key: self.used(now)[kind] + 1} for kind, key in _periods(now).items()}
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(self.counts, sort_keys=True, indent=1) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
