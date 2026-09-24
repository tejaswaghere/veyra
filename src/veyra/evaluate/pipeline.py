"""Gate → fit → preference → urgency → band and rank (HANDOFF §1, §8 'Band and order')."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from veyra.config import VeyraConfig
from veyra.evaluate.fit import FitResult, fit
from veyra.evaluate.gate import GateResult, gate
from veyra.evaluate.preference import PreferenceResult, preference
from veyra.evaluate.urgency import UrgencyResult, urgency
from veyra.models import Band, Decision, Evaluation, NormalizedJob, RawPosting, Remote
from veyra.normalize.posting import normalize_posting
from veyra.normalize.salary import salary_display

BAND_ORDER = {Band.STRONG: 0, Band.GOOD: 1, Band.REVIEW: 2, Band.BELOW: 3}


@dataclass(frozen=True)
class Breakdown:
    """Everything `explain` prints; `evaluation` is the compact form stored and rendered."""

    job: NormalizedJob
    gate: GateResult
    fit: FitResult
    preference: PreferenceResult
    urgency: UrgencyResult
    evaluation: Evaluation


def band_for(fit_score: int, decision: Decision, cfg: VeyraConfig) -> Band:
    """Band by fit only. A review decision caps the band at REVIEW; a reject is always BELOW."""
    bands = cfg.rules.bands
    if decision == Decision.REJECT:
        return Band.BELOW
    if decision == Decision.REVIEW:
        return Band.REVIEW if fit_score >= bands.review else Band.BELOW
    if fit_score >= bands.strong:
        return Band.STRONG
    if fit_score >= bands.good:
        return Band.GOOD
    if fit_score >= bands.review:
        return Band.REVIEW
    return Band.BELOW


def evaluate(
    job: NormalizedJob,
    cfg: VeyraConfig,
    *,
    now: datetime,
    first_seen_at: datetime | None = None,
    baseline: bool = False,
) -> Breakdown:
    g = gate(job, cfg)
    f = fit(job, cfg)
    p = preference(job, cfg)
    u = urgency(job, cfg, now=now, first_seen_at=first_seen_at, baseline=baseline)

    flags: list[str] = [*f.flags, *p.flags, *u.flags]
    if job.multi_level:
        flags.append("multi_level")
    if job.experience.conflict:
        flags.append("experience_conflict")
    if job.is_internship:
        flags.append("internship")

    fit_score = f.total
    pref = p.total
    ev = Evaluation(
        decision=g.decision,
        reasons=g.codes,
        fit_role=f.role,
        fit_experience=f.experience,
        fit_skills=f.skills,
        fit=fit_score,
        pref_location=p.location,
        pref_salary=p.salary,
        pref_company=p.company,
        pref_program=p.program,
        pref_availability=p.availability,
        preference=pref,
        urgency=u.tier,
        urgency_basis=u.basis,
        age_hours=u.age_hours,
        urgency_adj=u.adj,
        rank=fit_score + pref + u.adj,
        band=band_for(fit_score, g.decision, cfg),
        flags=tuple(dict.fromkeys(flags)),
    )
    return Breakdown(job, g, f, p, u, ev)


EVIDENCE_MAX_CHARS = 160


def _clip(text: str | None, limit: int = EVIDENCE_MAX_CHARS) -> str | None:
    if text is None or len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def job_remote(job: NormalizedJob) -> Remote:
    """One remote value for the job: 'india' beats 'unclear' beats 'global'; 'no' when nothing is remote."""
    kinds = {loc.remote for loc in job.locations}
    for kind in ("india", "unclear", "global"):
        if kind in kinds:
            return kind  # type: ignore[return-value]
    return "no"


def to_last_eval(b: Breakdown, cfg: VeyraConfig, *, evaluated_at: datetime) -> dict[str, Any]:
    """The compact, JSON-native evaluation stored on `JobRecord.last_eval` (HANDOFF §4).

    It carries everything `explain()` needs, so a stored job can be explained without its JD."""
    ev, job, f, p = b.evaluation, b.job, b.fit, b.preference
    exp = job.experience
    return {
        "decision": ev.decision.value,
        "band": ev.band.value,
        "fit": ev.fit,
        "rank": ev.rank,
        "reasons": list(ev.reasons),
        "flags": list(ev.flags),
        "fit_parts": {
            "role": f.role,
            "role_basis": f.role_basis,
            "experience": f.experience,
            "experience_basis": f.experience_basis,
            "skills": f.skills,
            "skills_basis": f.skills_basis,
        },
        "pref_parts": {
            "location": p.location,
            "salary": p.salary,
            "salary_basis": p.salary_basis,
            "company": p.company,
            "program": p.program,
            "availability": p.availability,
            "total": p.total,
        },
        "role_tier": job.role_tier.value,
        "role_match": job.role_match,
        "exp": {
            "min": exp.min_years,
            "max": exp.max_years,
            "requirement": exp.requirement,
            "evidence": _clip(exp.evidence),
        },
        "skills_matched": list(job.skills_matched),
        "skills_gap": list(job.skills_gap),
        "salary_display": salary_display(job.salary, internship=job.is_internship),
        "urgency_basis": ev.urgency_basis,
        "is_internship": job.is_internship,
        "remote": job_remote(job),
        "evaluated_at": evaluated_at.astimezone(UTC).isoformat(),
        "config_hash": cfg.config_hash,
    }


def process(
    raw: RawPosting,
    cfg: VeyraConfig,
    *,
    now: datetime,
    first_seen_at: datetime | None = None,
    baseline: bool = False,
) -> Breakdown:
    return evaluate(normalize_posting(raw, cfg), cfg, now=now, first_seen_at=first_seen_at, baseline=baseline)


def order(items: Iterable[Breakdown], cfg: VeyraConfig) -> list[Breakdown]:
    """Digest order: (band, −rank, −fit, company, title) for band_then_rank; −rank alone for rank."""

    def by_band(b: Breakdown) -> tuple[int, int, int, str, str]:
        ev = b.evaluation
        return (
            BAND_ORDER[ev.band],
            -ev.rank,
            -ev.fit,
            b.job.company_display.lower(),
            b.job.raw.title.lower(),
        )

    def by_rank(b: Breakdown) -> tuple[int]:
        return (-b.evaluation.rank,)

    key = by_band if cfg.rules.ordering == "band_then_rank" else by_rank
    return sorted(items, key=key)
