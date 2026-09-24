"""Posting dates (HANDOFF §6 Workday postedOn, §8 Urgency). `now` is always passed in (from the Clock)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from veyra.models import DatePrecision


@dataclass(frozen=True)
class ParsedDate:
    at: datetime | None  # UTC
    precision: DatePrecision
    open_ended: bool = False  # "30+ Days Ago": the posting is *at least* this old


UNKNOWN = ParsedDate(None, DatePrecision.UNKNOWN)

_WORKDAY = re.compile(
    r"^\s*(?:posted\s+)?(?:(?P<today>today)|(?P<yesterday>yesterday)|(?P<n>\d+)(?P<plus>\+)?\s+days?\s+ago)\s*$",
    re.IGNORECASE,
)


def parse_workday_posted(text: str | None, now: datetime) -> ParsedDate:
    """'Posted Today' → 0d, 'Posted Yesterday' → 1d, 'Posted 3 Days Ago' → 3d, '30+ Days Ago' → ≥30d.
    All precision `relative`. Unrecognised text → unknown."""
    if not text:
        return UNKNOWN
    m = _WORKDAY.match(text)
    if not m:
        return UNKNOWN
    days = 0 if m.group("today") else 1 if m.group("yesterday") else int(m.group("n"))
    return ParsedDate(now - timedelta(days=days), DatePrecision.RELATIVE, open_ended=bool(m.group("plus")))


def parse_iso(value: str | None) -> ParsedDate:
    """ISO-8601 timestamp (→ exact, UTC) or plain date 'YYYY-MM-DD' (→ day, midnight UTC)."""
    if not value:
        return UNKNOWN
    v = value.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            return ParsedDate(datetime.combine(date.fromisoformat(v), time(), UTC), DatePrecision.DAY)
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return UNKNOWN
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return ParsedDate(dt.astimezone(UTC), DatePrecision.EXACT)


def from_epoch_ms(ms: int | float | None) -> ParsedDate:
    if ms is None:
        return UNKNOWN
    return ParsedDate(datetime.fromtimestamp(ms / 1000, UTC), DatePrecision.EXACT)


def age_hours(at: datetime | None, now: datetime) -> float | None:
    return None if at is None else (now - at).total_seconds() / 3600


_MONTHS = {
    m: i
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1
    )
}
_DEADLINE_CUE = re.compile(
    r"(?:apply\s+(?:by|before)|last\s+date(?:\s+to\s+apply)?|application\s+deadline|deadline|closing\s+date|"
    r"applications?\s+close[sd]?(?:\s+on)?)\s*(?:is|:|-)?\s*",
    re.IGNORECASE,
)
_D_MON_Y = re.compile(r"(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]{3})[a-z]*\.?,?\s+(\d{4})", re.IGNORECASE)
_MON_D_Y = re.compile(r"([a-z]{3})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", re.IGNORECASE)
_NUMERIC = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})")  # Indian order: DD/MM/YYYY
_ISO_DAY = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def parse_deadline(text: str | None) -> date | None:
    """Application deadline stated in the JD ('Apply by 30 Sep 2026', 'Last date: 30/09/2026')."""
    if not text:
        return None
    for cue in _DEADLINE_CUE.finditer(text):
        tail = text[cue.end() : cue.end() + 40]
        try:
            if m := _ISO_DAY.match(tail):
                return date(int(m[1]), int(m[2]), int(m[3]))
            if (m := _D_MON_Y.match(tail)) and m[2].lower() in _MONTHS:
                return date(int(m[3]), _MONTHS[m[2].lower()], int(m[1]))
            if (m := _MON_D_Y.match(tail)) and m[1].lower() in _MONTHS:
                return date(int(m[3]), _MONTHS[m[1].lower()], int(m[2]))
            if m := _NUMERIC.match(tail):
                return date(int(m[3]), int(m[2]), int(m[1]))
        except ValueError:
            continue
    return None
