"""Urgency from posting age (HANDOFF §8 'Urgency').

best date = the source's published date when trusted (a Workday relative 'Posted N Days Ago' counts);
else the email Date for email sources; else first_seen_at – except on the baseline run, where it is unknown.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from veyra.config import VeyraConfig
from veyra.models import DatePrecision, NormalizedJob, UrgencyTier
from veyra.normalize.dates import age_hours, parse_deadline, parse_workday_posted

Basis = Literal["published", "first_seen", "email", "unknown"]
DEADLINE_SOON_DAYS = 3


@dataclass(frozen=True)
class UrgencyResult:
    tier: UrgencyTier
    basis: Basis
    best_date: datetime | None
    age_hours: float | None
    adj: int
    flags: tuple[str, ...]


def best_date(
    job: NormalizedJob, *, first_seen_at: datetime | None, baseline: bool
) -> tuple[datetime | None, Basis]:
    raw = job.raw
    published = raw.published_at if raw.published_precision != DatePrecision.UNKNOWN else None
    if published is None and raw.posted_relative_text:
        published = parse_workday_posted(raw.posted_relative_text, raw.retrieved_at).at
    if published is not None:
        return published, "email" if raw.source.startswith("email:") else "published"
    if first_seen_at is not None and not baseline:
        return first_seen_at, "first_seen"
    return None, "unknown"


def urgency(
    job: NormalizedJob, cfg: VeyraConfig, *, now: datetime, first_seen_at: datetime | None, baseline: bool
) -> UrgencyResult:
    hours, adjust = cfg.rules.urgency.hours, cfg.rules.urgency.adjust
    at, basis = best_date(job, first_seen_at=first_seen_at, baseline=baseline)
    age = age_hours(at, now)
    flags: list[str] = []

    if age is None:
        tier, adj = UrgencyTier.UNKNOWN, adjust.unknown
    elif age <= hours.high:
        tier, adj = UrgencyTier.HIGH, adjust.high
    elif age <= hours.medium:
        tier, adj = UrgencyTier.MEDIUM, adjust.medium
    elif age <= hours.low:
        tier, adj = UrgencyTier.LOW, adjust.low
    else:
        tier, adj = UrgencyTier.STALE, adjust.stale
        flags.append("stale")

    deadline = parse_deadline(job.raw.description_text)
    if deadline is not None and now.date() <= deadline <= now.date() + timedelta(days=DEADLINE_SOON_DAYS):
        flags.append("deadline_soon")

    return UrgencyResult(tier, basis, at, age, adj, tuple(flags))
