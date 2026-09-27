"""The Telegram digest (HANDOFF §12): HTML parse mode, every dynamic string escaped, messages split at
≤ 4,000 characters on entry boundaries only, dates and times in the digest timezone (IST).

Pure: records + health + config + `now` in, message strings out. `explain()` supplies the ✓/△/⚠ line.
"""

from __future__ import annotations

import html
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from veyra.config import VeyraConfig
from veyra.dedupe import AGGREGATOR_KINDS, digest_order, source_kind
from veyra.evaluate.explain import explain_record, render_line
from veyra.models import Band, JobRecord, SourceHealth

MAX_MESSAGE_CHARS = 4000
FRESHNESS_ICON = {"high": "🟢", "medium": "🟡", "low": "⚪", "stale": "🟤", "unknown": "▫️"}
_HTTP_STATUS = re.compile(r"HTTP \d{3}")


def esc(text: object) -> str:
    """Escape & < > (and quotes, for href attributes) in dynamic text."""
    return html.escape(str(text), quote=True)


@dataclass(frozen=True)
class Freshness:
    tier: str  # high | medium | low | stale | unknown
    age_h: float | None

    @property
    def icon(self) -> str:
        return FRESHNESS_ICON[self.tier]

    def label(self, *, detailed: bool) -> str:
        if self.age_h is None:
            return f"{self.icon} age unknown"
        if self.age_h < 24:
            return f"{self.icon} {'posted today' if detailed else 'today'}"
        return f"{self.icon} {self.age_h / 24:.0f}d"


def freshness(rec: JobRecord, cfg: VeyraConfig, now: datetime) -> Freshness:
    """Same tiers as evaluate/urgency.py, from the stored dates: the posting date when known, else first seen
    (unless the job only ever had an unknown date, e.g. from the baseline run)."""
    basis = rec.last_eval.get("urgency_basis", "unknown")
    at = (
        rec.published_at
        if basis in ("published", "email")
        else rec.first_seen_at
        if basis == "first_seen"
        else None
    )
    if at is None:
        return Freshness("unknown", None)
    age = max(0.0, (now - at).total_seconds() / 3600)
    hours = cfg.rules.urgency.hours
    tier = (
        "high"
        if age <= hours.high
        else "medium"
        if age <= hours.medium
        else "low"
        if age <= hours.low
        else "stale"
    )
    return Freshness(tier, age)


def apply_url(rec: JobRecord) -> str:
    """The direct-ATS posting when there is one, else the first source's URL."""
    direct = [r for r in rec.sources if source_kind(r.source) not in AGGREGATOR_KINDS]
    return (direct or rec.sources)[0].url if rec.sources else rec.canonical_url


def _where(rec: JobRecord) -> str:
    if not rec.locations:
        return "location unknown"
    extra = f" +{len(rec.locations) - 2}" if len(rec.locations) > 2 else ""
    return ", ".join(rec.locations[:2]) + extra


def _link(rec: JobRecord) -> str:
    return f'<a href="{esc(apply_url(rec))}">Apply</a>'


def detailed_entry(n: int, rec: JobRecord, cfg: VeyraConfig, now: datetime) -> str:
    le = rec.last_eval
    fresh = freshness(rec, cfg, now)
    salary = le.get("salary_display") or "₹ Not disclosed"
    meta = [f"Fit {le['fit']}", esc(salary), fresh.label(detailed=True)]
    if le.get("is_internship"):
        meta.append("🎓 internship")
    meta.append(rec.veyra_id)
    lines = [
        f"{n}. <b>{esc(rec.title)}</b> — {esc(rec.company_display)} — {esc(_where(rec))}",
        "   " + " · ".join(meta),
    ]
    if cfg.rules.digest.show_gaps and (gaps := render_line(explain_record(rec, now=now))):
        lines.append(f"   {esc(gaps)}")
    lines.append(f"   {_link(rec)}")
    return "\n".join(lines)


def compact_entry(n: int, rec: JobRecord, cfg: VeyraConfig, now: datetime) -> str:
    le = rec.last_eval
    parts = [f"{n}. {esc(rec.title)} — {esc(rec.company_display)} — {esc(_where(rec))}", f"Fit {le['fit']}"]
    if le.get("salary_display"):
        parts.append(esc(le["salary_display"]))
    parts += [freshness(rec, cfg, now).label(detailed=False), _link(rec)]
    return " · ".join(parts)


def _short_error(h: SourceHealth) -> str:
    m = _HTTP_STATUS.search(h.last_error or "")
    return m.group(0) if m else (h.last_error or "error").split(":", 1)[0]


def health_line(health: Sequence[SourceHealth]) -> str:
    """'Sources 7/8 OK · ⚠ workday:citi failed 2× (HTTP 429) · …' (escaped)."""
    ok = sum(1 for h in health if h.status == "ok")
    parts = [f"Sources {ok}/{len(health)} OK"]
    for h in health:
        if h.status == "failed":
            times = f" {h.consecutive_failures}×" if h.consecutive_failures > 1 else ""
            parts.append(f"⚠ {h.source} failed{times} ({_short_error(h)})")
        elif h.status == "warn_zero":
            hint = " (check parser)" if h.source.startswith("email:") else ""
            parts.append(f"⚠ {h.source} 0 retrieved{hint}")
        elif h.status == "partial":
            parts.append(f"⚠ {h.source} partial")
        elif h.status == "skipped":
            parts.append(f"{h.source} skipped")
    return esc(" · ".join(parts))


NEW_SECTION, SAME_SECTION = "\n\n", "\n"
Block = str | tuple[str, str]  # text, or (separator before it, text)


def split_messages(blocks: Sequence[Block], limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    """Pack blocks into messages of at most `limit` characters, splitting only between blocks (entries).
    A plain string starts a new section (blank line before it); `(SAME_SECTION, text)` continues one.
    A single block longer than `limit` is split between its lines."""
    messages: list[str] = []
    current = ""
    for block in blocks:
        sep, text = (NEW_SECTION, block) if isinstance(block, str) else block
        pieces = [text] if len(text) <= limit else _split_long(text, limit)
        for piece in pieces:
            candidate = f"{current}{sep}{piece}" if current else piece
            if len(candidate) <= limit:
                current = candidate
            else:
                messages.append(current)
                current = piece
    if current:
        messages.append(current)
    return messages


def _split_long(block: str, limit: int) -> list[str]:
    out, current = [], ""
    for line in block.split("\n"):
        line = line[:limit]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) <= limit:
            current = candidate
        else:
            out.append(current)
            current = line
    return [*out, current] if current else out


def _date(now: datetime, cfg: VeyraConfig) -> str:
    return now.astimezone(ZoneInfo(cfg.rules.digest.timezone)).strftime("%a %d %b")


def render_digest(
    shown: Sequence[JobRecord],
    health: Sequence[SourceHealth],
    cfg: VeyraConfig,
    *,
    now: datetime,
    eligible: int,
    attached: bool,
) -> list[str]:
    """The daily digest. `shown` = new jobs (strong/good/review), `eligible` = rows in the attached CSV."""
    d = cfg.rules.digest
    title = f"<b>Veyra · Morning Radar</b> — {_date(now, cfg)}"
    if not shown:
        return [f"{title} — 0 new relevant jobs today · {health_line(health)}"]

    ordered = digest_order(list(shown), cfg)
    by_band = {
        b: [r for r in ordered if r.last_eval["band"] == b] for b in (Band.STRONG, Band.GOOD, Band.REVIEW)
    }
    strong, good, review = by_band[Band.STRONG], by_band[Band.GOOD], by_band[Band.REVIEW]
    head = f"{len(ordered)} new · <b>{len(strong)} strong</b> · {len(good)} good · {len(review)} to review"
    blocks: list[Block] = [f"{title}\n{head}"]

    detailed = [*strong, *good][: d.top_n]
    compact = [r for r in good if r not in detailed][: d.compact_good_max]
    n = 0
    for band, header in ((Band.STRONG, "🔥 <b>Strong matches</b>"), (Band.GOOD, "👍 <b>Good matches</b>")):
        entries = []
        for rec in (r for r in detailed if r.last_eval["band"] == band):
            n += 1
            entries.append(detailed_entry(n, rec, cfg, now))
        if band == Band.GOOD:
            for rec in compact:
                n += 1
                entries.append(compact_entry(n, rec, cfg, now))
        if entries:
            blocks.append(f"{header}\n{entries[0]}")
            blocks += [(SAME_SECTION, e) for e in entries[1:]]
    more_good = len(good) - sum(1 for r in [*detailed, *compact] if r.last_eval["band"] == Band.GOOD)
    if more_good > 0:
        blocks.append((SAME_SECTION, f"… and {more_good} more good matches in the attached list"))
    if review:
        listed = " · ".join(
            f"{esc(r.title)} — {esc(r.company_display)} — {esc(_where(r))}" for r in review[: d.review_max]
        )
        more = f" · +{len(review) - d.review_max} more" if len(review) > d.review_max else ""
        blocks.append(f"🔎 <b>Review</b> ({len(review)}): {listed}{more}")

    footer = [f"📊 {health_line(health)}"]
    attach = [f"📎 Full list attached ({eligible} eligible)."] if attached else []
    if any(source_kind(s.source) == "adzuna" for r in ordered for s in r.sources):
        attach.append("Jobs by Adzuna.")
    if attach:
        footer.append(" ".join(attach))
    blocks.append("\n".join(footer))
    return split_messages(blocks)


def render_backlog(
    top: Sequence[JobRecord], health: Sequence[SourceHealth], cfg: VeyraConfig, *, now: datetime
) -> list[str]:
    """The one-time message of the baseline run: the best open STRONG/GOOD jobs already on the boards."""
    title = f"<b>Veyra · Backlog</b> — {_date(now, cfg)}"
    intro = (f"{title}\nFirst run: everything currently open is recorded as seen. "
             f"The top {len(top)} strong/good jobs already posted:")  # fmt: skip
    entries = [detailed_entry(n, r, cfg, now) for n, r in enumerate(top, 1)]
    blocks: list[Block] = [intro]
    if entries:
        blocks += [entries[0], *((SAME_SECTION, e) for e in entries[1:])]
    blocks.append(f"📊 {health_line(health)}\nFrom tomorrow: only new jobs.")
    return split_messages(blocks)
