"""Weekly report (HANDOFF §12 "Weekly (Sundays)"). M6 ships a stub: source volume over the last runs.

The full report (unique contribution, overlap, duplicate/stale rates, missed.yaml recall, application
funnel) arrives in M10.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from zoneinfo import ZoneInfo

from veyra.config import VeyraConfig
from veyra.digest.render import esc
from veyra.models import SourceHealth


def is_weekly_day(now: datetime, cfg: VeyraConfig) -> bool:
    return now.astimezone(ZoneInfo(cfg.rules.digest.timezone)).weekday() == 6  # Sunday


def render_weekly(health: Sequence[SourceHealth], cfg: VeyraConfig, *, now: datetime) -> str:
    day = now.astimezone(ZoneInfo(cfg.rules.digest.timezone)).strftime("%d %b")
    lines = [f"<b>Veyra · Weekly</b> — week to {day}", "Retrieved per source over the last 7 runs:"]
    for h in sorted(health, key=lambda h: -sum(h.recent_retrieved)):
        runs = len(h.recent_retrieved)
        lines.append(
            f"• {esc(h.source)}: {sum(h.recent_retrieved)} in {runs} run{'s' * (runs != 1)} · {esc(h.status)}"
        )
    lines.append("<i>Full weekly report (overlap, recall, application funnel) arrives in M10.</i>")
    return "\n".join(lines)
