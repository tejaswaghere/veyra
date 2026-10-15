"""`veyra explain`: the single producer of explanation text (HANDOFF §8), plus fixture loading (§13).

`explain()` works from a stored `last_eval` alone, so any job Veyra has seen can be explained later without
its JD. `render_full` is the CLI view; `render_line` is the digest's ✓/△/⚠ line.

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

Dedupe cases (9, 10) replace `posting:` with `runs: [{hours_later: 0, postings: [...]}, ...]`; each posting
uses the format above, and `now` for run k is the fixture `now` + `hours_later`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from veyra.config import VeyraConfig
from veyra.evaluate.gate import HARD
from veyra.evaluate.pipeline import Breakdown, to_last_eval
from veyra.models import DatePrecision, JobRecord, RawPosting, SalaryRaw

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


def posting_from_dict(p: Mapping[str, Any], *, stem: str, now: datetime) -> RawPosting:
    """One fixture `posting:` mapping → RawPosting (format in the module docstring)."""
    unknown = set(p) - _POSTING_KEYS
    if unknown:
        raise ValueError(f"{stem}: unknown posting keys {sorted(unknown)}")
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
    return RawPosting(
        source=p.get("source", "fixture"),
        source_job_id=str(p.get("source_job_id", stem)),
        title=p["title"],
        company_name=p.get("company_name"),
        company_id=p.get("company_id"),
        locations_raw=tuple(p.get("locations", ())),
        url=p.get("url", f"https://example.com/jobs/{stem}"),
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


def evaluation_fixtures(directory: Path | str) -> list[Path]:
    """The single-posting fixtures in a directory (dedupe fixtures with `runs:` are left out)."""
    paths = sorted(Path(directory).glob("*.yaml"))
    return [p for p in paths if "posting" in yaml.safe_load(p.read_text(encoding="utf-8"))]


def load_fixture(path: Path | str) -> Fixture:
    path = Path(path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    now = _dt(data["now"]) if "now" in data else FIXTURE_NOW
    raw = posting_from_dict(data["posting"], stem=path.stem, now=now)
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


# ── explanation ───────────────────────────────────────────────────────────────────────────────────────────

_SKILL_DISPLAY = {
    "sql": "SQL", "aws": "AWS", "gcp": "GCP", "llm": "LLM", "rag": "RAG", "rest api": "REST API",
    "power bi": "Power BI", "generative ai": "Generative AI", "numpy": "NumPy", "pytorch": "PyTorch",
    "tensorflow": "TensorFlow", "xgboost": "XGBoost", "mongodb": "MongoDB", "opencv": "OpenCV",
    "fastapi": "FastAPI", "langchain": "LangChain", "c++": "C++", "scikit-learn": "scikit-learn",
    "pandas": "pandas",
}  # fmt: skip

# flag → (full text, short text for the digest line). Flags not listed here are informational only.
_WARNINGS = {
    "no_jd": ("no JD: skills checked against the title only", "no JD"),
    "partial_jd": ("partial JD (snippet only)", "partial JD"),
    "immediate_joiner": ("immediate joiner", "immediate joiner"),
    "multi_level": ("multi-level title", "multi-level title"),
    "remote_unclear": ("remote scope unclear", "remote scope unclear"),
    "location_unknown": ("location unknown", "location unknown"),
    "experience_conflict": ("fresher markers vs a hard experience requirement", "experience conflict"),
    "experience_unverified": ("snippet states no experience: check the posting", "exp not stated"),
    "stale": ("stale posting", "stale"),
    "deadline_soon": ("application deadline within 3 days", "deadline soon"),
}  # fmt: skip


def skill_name(skill: str) -> str:
    return _SKILL_DISPLAY.get(skill, skill[:1].upper() + skill[1:])


def _age(at: datetime, now: datetime) -> str:
    hours = max(0.0, (now - at).total_seconds() / 3600)
    return f"{hours:.0f}h" if hours < 48 else f"{hours / 24:.0f}d"


def _years(exp: Mapping[str, Any]) -> str:
    lo, hi = exp.get("min"), exp.get("max")
    if lo is None:
        return "none stated"
    span = f"{lo:g}–{hi:g}" if hi is not None else f"{lo:g}+"
    return f"{span} yrs, {exp.get('requirement')}"


@dataclass(frozen=True)
class Explanation:
    """Why a job scored what it did, built from a stored `last_eval` plus a few record fields."""

    title: str
    company: str
    decision: str
    band: str
    fit: int
    preference: int
    urgency_adj: int
    rank: int
    reasons: tuple[str, ...]  # "✗ SENIORITY: senior" (hard) / "? LEVEL_REVIEW: …" (review)
    fit_parts: tuple[str, ...]
    pref_parts: tuple[str, ...]
    evidence: str | None  # the experience sentence, quoted by the renderers
    pros: tuple[str, ...]  # matched skills, display names
    gaps: tuple[str, ...]  # watch skills the JD also asks for
    warnings: tuple[tuple[str, str], ...]  # (full, short)
    skills_checked: bool  # False without a JD: unknown ≠ match
    freshness: str
    footer: str  # flags · config hash · evaluated at


def explain(
    last_eval: Mapping[str, Any],
    *,
    title: str,
    company: str,
    locations: Sequence[str],
    published_at: datetime | None,
    first_seen_at: datetime | None,
    now: datetime,
    reason_evidence: Mapping[str, str] | None = None,
) -> Explanation:
    """The single producer of explanation text (HANDOFF §8) for the CLI and the digest.

    `reason_evidence` (code → triggering text) exists only when the job was just evaluated; a stored record
    keeps the reason codes and the experience sentence."""
    le = last_eval
    fp, pp, exp = le["fit_parts"], le["pref_parts"], le["exp"]
    flags = list(le["flags"])
    urgency_adj = le["rank"] - le["fit"] - pp["total"]
    evidence_by_code = reason_evidence or {}

    reasons = tuple(
        f"{'✗' if code in HARD else '?'} {code}"
        + (f": {evidence_by_code[code]}" if code in evidence_by_code else "")
        for code in le["reasons"]
    )
    role_detail = f" (title → {le['role_tier']}: '{le['role_match']}')" if le.get("role_match") else ""
    fit_parts = (
        f"role        {fp['role']:>3}  {fp['role_basis']}{role_detail}",
        f"experience  {fp['experience']:>3}  {fp['experience_basis']} ({_years(exp)})",
        f"skills      {fp['skills']:>3}  {fp['skills_basis']}",
    )
    salary = le.get("salary_display")
    remote = le.get("remote", "no")
    pref_parts = (
        f"location      {pp['location']:+d}  {', '.join(locations) or 'none'}"
        + (f" (remote: {remote})" if remote != "no" else ""),
        f"salary        {pp['salary']:+d}  "
        + (f"{salary} ({pp['salary_basis']})" if salary else pp["salary_basis"]),
        f"company       {pp['company']:+d}  boost",
        f"program       {pp['program']:+d}  internship={le['is_internship']}",
        f"availability  {pp['availability']:+d}",
    )

    basis = le["urgency_basis"]
    if basis in ("published", "email") and published_at is not None:
        freshness = f"{'posted' if basis == 'published' else 'alert email'} {_age(published_at, now)} ago"
        if first_seen_at is not None:
            freshness += f" · first seen {_age(first_seen_at, now)} ago"
    elif basis == "first_seen" and first_seen_at is not None:
        freshness = f"first seen {_age(first_seen_at, now)} ago (no posting date)"
    else:
        freshness = "age unknown"
    freshness += f" ({basis}) · urgency {urgency_adj:+d}"

    warnings = []
    for flag in flags:
        if flag not in _WARNINGS:
            continue
        full, short = _WARNINGS[flag]
        if flag == "immediate_joiner" and pp["availability"]:
            full = f"{full} ({pp['availability']:+d})"
        warnings.append((full, short))

    return Explanation(
        title=title,
        company=company,
        decision=le["decision"],
        band=le["band"],
        fit=le["fit"],
        preference=pp["total"],
        urgency_adj=urgency_adj,
        rank=le["rank"],
        reasons=reasons,
        fit_parts=fit_parts,
        pref_parts=pref_parts,
        evidence=exp.get("evidence"),
        pros=tuple(skill_name(s) for s in le["skills_matched"]),
        gaps=tuple(skill_name(s) for s in le["skills_gap"]),
        warnings=tuple(warnings),
        skills_checked="no_jd" not in flags,
        freshness=freshness,
        footer=f"Flags {', '.join(flags) or '—'} · config {le['config_hash']} · "
        f"evaluated {le['evaluated_at']}",
    )


def render_full(e: Explanation) -> str:
    """The `veyra explain` view."""
    lines = [
        f"{e.title} — {e.company}",
        f"  decision  {e.decision.upper()} · band {e.band.upper()} · fit {e.fit} · "
        f"preference {e.preference:+d} · urgency {e.urgency_adj:+d} · rank {e.rank}",
        "",
        "Gate",
        *([f"  {r}" for r in e.reasons] or ["  ✓ no reasons fired"]),
        "",
        f"Fit {e.fit}/100",
        *(f"  {x}" for x in e.fit_parts),
    ]
    if e.evidence:
        lines.append(f"              evidence: “{e.evidence}”")
    lines += [
        f"  ✓ matched:       {', '.join(e.pros) or '—'}"
        + ("" if e.skills_checked else "   (title only: no JD)"),
        f"  △ also asks for: {', '.join(e.gaps) or '—'}",
        "",
        f"Preference {e.preference:+d}",
        *(f"  {x}" for x in e.pref_parts),
        "",
        f"Freshness  {e.freshness}",
        f"Warnings   {'; '.join(full for full, _ in e.warnings) or '—'}",
        e.footer,
    ]
    return "\n".join(lines)


def render_line(e: Explanation) -> str:
    """The digest's compact ✓/△/⚠ line (HANDOFF §12)."""
    parts = []
    if e.pros:
        parts.append("✓ " + ", ".join(e.pros))
    if e.gaps:
        parts.append("△ " + ", ".join(e.gaps))
    if not e.skills_checked:
        parts.append("(no JD details)")
    shown = [short for _, short in e.warnings if short != "no JD"]
    if shown:
        parts.append("⚠ " + ", ".join(shown))
    return "   ".join(parts)


def explain_breakdown(b: Breakdown, cfg: VeyraConfig, *, now: datetime) -> Explanation:
    """Explain a job that was just evaluated (fixtures, dry runs). Same path as a stored record, plus the
    gate's evidence text."""
    u = b.urgency
    return explain(
        to_last_eval(b, cfg, evaluated_at=now),
        title=b.job.raw.title,
        company=b.job.company_display,
        locations=b.job.raw.locations_raw,
        published_at=u.best_date if u.basis in ("published", "email") else None,
        first_seen_at=u.best_date if u.basis == "first_seen" else None,
        now=now,
        reason_evidence={r.code: r.evidence for r in b.gate.reasons},
    )


def explain_record(rec: JobRecord, *, now: datetime) -> Explanation:
    """Explain a stored job: `last_eval` + record fields only, no JD needed."""
    return explain(
        rec.last_eval,
        title=rec.title,
        company=rec.company_display,
        locations=rec.locations,
        published_at=rec.published_at,
        first_seen_at=rec.first_seen_at,
        now=now,
    )
