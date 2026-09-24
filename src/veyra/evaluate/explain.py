"""`veyra explain`: fixture loading and a human-readable score breakdown (HANDOFF §8, §13 golden cases).

Fixture format (tests/fixtures/jobs/*.yaml):

    name: short description
    now: "2026-09-24T01:47:00Z"          # optional; the evaluation clock (default FIXTURE_NOW)
    posting:
      title: ...                          # required; every other key is optional
      source: workday:redhat              # default "fixture"
      company_name / company_id / url / apply_url / requisition_id / employment_type / remote_hint
      locations: [...]
      description: "..." | null           # null → no JD
      description_is_partial: false
      published_hours_ago: 8              # or published_at: ISO string; omit → unknown
      posted_relative_text: "Posted 3 Days Ago"
      salary: {min, max, currency, period, is_estimated, source_field}
      extra: {...}
    context: {first_seen_hours_ago: 2, baseline: false}
    expected: {...}                       # used by tests only
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from veyra.evaluate.pipeline import Breakdown
from veyra.models import DatePrecision, RawPosting, SalaryKind, SalaryRaw

FIXTURE_NOW = datetime(2026, 9, 24, 1, 47, tzinfo=UTC)  # 07:17 IST, the scheduled run time
_POSTING_KEYS = {
    "title", "source", "source_job_id", "company_name", "company_id", "locations", "url", "apply_url",
    "description", "description_is_partial", "published_hours_ago", "published_at", "posted_relative_text",
    "salary", "employment_type", "remote_hint", "requisition_id", "extra",
}  # fmt: skip


@dataclass(frozen=True)
class Fixture:
    path: Path
    name: str
    raw: RawPosting
    now: datetime
    first_seen_at: datetime | None
    baseline: bool
    expected: dict[str, Any]


def _dt(value: Any) -> datetime:
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def load_fixture(path: Path | str) -> Fixture:
    path = Path(path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    p: dict[str, Any] = data["posting"]
    unknown = set(p) - _POSTING_KEYS
    if unknown:
        raise ValueError(f"{path.name}: unknown posting keys {sorted(unknown)}")
    now = _dt(data["now"]) if "now" in data else FIXTURE_NOW

    if "published_at" in p:
        published, precision = _dt(p["published_at"]), DatePrecision.EXACT
    elif "published_hours_ago" in p:
        published, precision = now - timedelta(hours=float(p["published_hours_ago"])), DatePrecision.EXACT
    else:
        published, precision = None, DatePrecision.UNKNOWN

    s = p.get("salary")
    salary = (
        SalaryRaw(
            min=s.get("min"),
            max=s.get("max"),
            currency=s.get("currency", "INR"),
            period=s.get("period", "year"),
            is_estimated=bool(s.get("is_estimated", False)),
            source_field=s.get("source_field", "fixture"),
        )
        if s
        else None
    )
    raw = RawPosting(
        source=p.get("source", "fixture"),
        source_job_id=str(p.get("source_job_id", path.stem)),
        title=p["title"],
        company_name=p.get("company_name"),
        company_id=p.get("company_id"),
        locations_raw=tuple(p.get("locations", ())),
        url=p.get("url", f"https://example.com/jobs/{path.stem}"),
        apply_url=p.get("apply_url"),
        description_text=p.get("description"),
        description_is_partial=bool(p.get("description_is_partial", False)),
        published_at=published,
        published_precision=precision,
        posted_relative_text=p.get("posted_relative_text"),
        salary_raw=salary,
        employment_type=p.get("employment_type"),
        remote_hint=p.get("remote_hint"),
        requisition_id=p.get("requisition_id"),
        retrieved_at=now,
        extra=p.get("extra", {}),
    )
    ctx = data.get("context", {})
    first_seen = (
        now - timedelta(hours=float(ctx["first_seen_hours_ago"])) if "first_seen_hours_ago" in ctx else None
    )
    return Fixture(
        path=path,
        name=data.get("name", path.stem),
        raw=raw,
        now=now,
        first_seen_at=first_seen,
        baseline=bool(ctx.get("baseline", False)),
        expected=data.get("expected", {}),
    )


def _salary_line(b: Breakdown) -> str:
    s = b.job.salary
    if s.kind == SalaryKind.UNDISCLOSED:
        stated = "not disclosed"
    elif s.kind == SalaryKind.ESTIMATED:
        stated = "estimated by source (hidden, never scored)"
    else:
        rng = "–".join(f"{v:,.0f}" for v in (s.min, s.max) if v is not None)
        stated = f"{s.currency} {rng} per {s.period or '?'}"
    return f"{stated} → {b.preference.salary:+d} ({b.preference.salary_basis})"


def explain(b: Breakdown) -> str:
    job, ev, f, p, u = b.job, b.evaluation, b.fit, b.preference, b.urgency
    exp = job.experience
    exp_stated = (
        "none stated"
        if exp.min_years is None
        else f"{exp.min_years:g}{'–' + format(exp.max_years, 'g') if exp.max_years is not None else '+'} yrs "
        f"({exp.requirement})"
    )
    locs = ", ".join(f"{loc.raw} → tier {loc.tier} ({loc.remote})" for loc in job.locations) or "none"
    lines = [
        f"{job.raw.title} — {job.company_display}",
        f"  decision  {ev.decision.value.upper()} · band {ev.band.value.upper()} · "
        f"fit {ev.fit} · preference {ev.preference:+d} · urgency {ev.urgency_adj:+d} · rank {ev.rank}",
        "",
        "Gate",
    ]
    if b.gate.reasons:
        for r in b.gate.reasons:
            lines.append(f"  {'✗' if r.hard else '?'} {r.code}: {r.evidence}")
    else:
        lines.append("  ✓ no reasons fired")
    lines += [
        "",
        f"Fit {ev.fit}/100",
        f"  role        {f.role:>3}  {f.role_basis} (title '{job.title_clean}', matched '{job.role_match}')",
        f"  experience  {f.experience:>3}  {f.experience_basis} ({exp_stated}"
        + (f"; fresher: {', '.join(exp.fresher_signals)}" if exp.fresher_signals else "")
        + ")",
        f"  skills      {f.skills:>3}  {f.skills_basis}",
    ]
    if exp.evidence:
        lines.append(f"              evidence: “{exp.evidence}”")
    lines += [
        f"  ✓ matched: {', '.join(job.skills_matched) or '—'}",
        f"  △ gap:     {', '.join(job.skills_gap) or '—'}",
        "",
        f"Preference {ev.preference:+d} (raw {p.raw_total:+d}, capped to [{p.cap_min}, {p.cap_max}])",
        f"  location      {p.location:+d}  {locs}",
        f"  salary        {p.salary:+d}  {_salary_line(b)}",
        f"  company       {p.company:+d}  boost for {job.company_id or 'unknown company'}",
        f"  program       {p.program:+d}  internship={job.is_internship} ppo={job.has_ppo}",
        f"  availability  {p.availability:+d}  immediate_joiner={job.immediate_joiner}",
        "",
        f"Urgency {u.tier.value} {u.adj:+d}  basis {u.basis}, "
        + (f"age {u.age_hours:.1f}h" if u.age_hours is not None else "age unknown"),
        f"Level {job.level}"
        + (f" ({job.level_evidence})" if job.level_evidence else "")
        + f" · batch years {list(job.batch_years) or '—'}",
        f"Flags {', '.join(ev.flags) or '—'}",
    ]
    return "\n".join(lines)
