"""Preference −10…+15 = location + salary + company + program + availability, clipped (HANDOFF §8, §9).

Preference only moves `rank` within a band. It never touches the gate decision or the band (tested invariant).
"""

from __future__ import annotations

from dataclasses import dataclass

from veyra.config import VeyraConfig
from veyra.models import NormalizedJob, SalaryKind


@dataclass(frozen=True)
class PreferenceResult:
    location: int
    salary: int
    salary_basis: str
    company: int
    program: int
    availability: int
    flags: tuple[str, ...]
    cap_min: int
    cap_max: int

    @property
    def raw_total(self) -> int:
        return self.location + self.salary + self.company + self.program + self.availability

    @property
    def total(self) -> int:
        return max(self.cap_min, min(self.cap_max, self.raw_total))


def salary_bonus(job: NormalizedJob, cfg: VeyraConfig) -> tuple[int, str]:
    prefs = cfg.profile.salary
    s = job.salary
    if not prefs.enabled:
        return 0, "salary scoring disabled"
    if s.kind == SalaryKind.UNDISCLOSED:
        return prefs.undisclosed_bonus, "not disclosed"
    if s.kind == SalaryKind.ESTIMATED:
        return prefs.undisclosed_bonus, "estimated by source – ignored"
    if job.is_internship and not prefs.score_internship_stipends:
        return 0, "internship stipend – not scored"
    lo, hi = s.annual_inr_min, s.annual_inr_max
    if lo is None and hi is None:
        return prefs.undisclosed_bonus, f"not annualisable to INR ({s.currency}, period {s.period})"
    value = (lo + hi) / 2 if lo is not None and hi is not None else (lo if lo is not None else hi)
    assert value is not None
    lpa = f"₹{value / 100_000:g} LPA"
    if value >= prefs.strong_preference:
        return prefs.bonus_at_strong, f"{lpa} ≥ strong {prefs.strong_preference / 100_000:g} LPA"
    if value >= prefs.minimum_preference:
        return prefs.bonus_at_minimum, f"{lpa} ≥ minimum {prefs.minimum_preference / 100_000:g} LPA"
    return prefs.below_minimum_penalty, f"{lpa} below minimum {prefs.minimum_preference / 100_000:g} LPA"


def company_boost(job: NormalizedJob, cfg: VeyraConfig) -> int:
    for c in cfg.sources.companies:
        if c.id == job.company_id:
            return c.boost
    return 0


def preference(job: NormalizedJob, cfg: VeyraConfig) -> PreferenceResult:
    rules, locs = cfg.rules.preference, cfg.profile.locations
    flags: list[str] = []

    if job.best_tier is None:
        location = 0
        flags.append("location_unknown")
    else:
        location = locs.tiers[job.best_tier].bonus
    if any(loc.remote == "unclear" for loc in job.locations):
        flags.append("remote_unclear")

    salary, salary_basis = salary_bonus(job, cfg)
    program = rules.internship_ppo_bonus if job.is_internship and job.has_ppo else 0
    availability = rules.immediate_joiner_penalty if job.immediate_joiner and not job.is_internship else 0
    if availability:
        flags.append("immediate_joiner")

    return PreferenceResult(
        location=location,
        salary=salary,
        salary_basis=salary_basis,
        company=company_boost(job, cfg),
        program=program,
        availability=availability,
        flags=tuple(flags),
        cap_min=rules.cap_min,
        cap_max=rules.cap_max,
    )
