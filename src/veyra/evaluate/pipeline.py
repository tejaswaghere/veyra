"""Gate → fit → preference → urgency → band and rank (HANDOFF §1, §8 'Band and order')."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from veyra.config import VeyraConfig
from veyra.evaluate.fit import FitResult, fit
from veyra.evaluate.gate import GateResult, gate
from veyra.evaluate.preference import PreferenceResult, preference
from veyra.evaluate.urgency import UrgencyResult, urgency
from veyra.models import Band, Decision, Evaluation, NormalizedJob, RawPosting
from veyra.normalize.posting import normalize_posting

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
