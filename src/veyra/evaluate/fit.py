"""Fit score 0–100 = role + experience + skills (HANDOFF §8 'Fit'). Points come from rules.yaml."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from veyra.config import VeyraConfig
from veyra.evaluate.gate import core_skill_count
from veyra.models import NormalizedJob, RoleTier


@dataclass(frozen=True)
class FitResult:
    role: int
    role_basis: str
    experience: int
    experience_basis: str  # the experience_points key used
    skills: int
    skills_basis: str
    flags: tuple[str, ...]

    @property
    def total(self) -> int:
        return self.role + self.experience + self.skills


def round_half_up(x: float) -> int:
    return int(Decimal(str(x)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def role_points(job: NormalizedJob, cfg: VeyraConfig) -> tuple[int, str]:
    pts = cfg.rules.fit.role_points
    match job.role_tier:
        case RoleTier.PRIMARY:
            return pts.primary, "primary"
        case RoleTier.ADJACENT:
            return pts.adjacent, "adjacent"
        case RoleTier.BACKUP:
            return pts.backup, "backup"
        case RoleTier.AMBIGUOUS:
            if core_skill_count(job, cfg) >= cfg.rules.fit.ambiguous_skill_evidence_min_core:
                return pts.ambiguous_with_skill_evidence, "ambiguous_with_skill_evidence"
            return pts.ambiguous, "ambiguous"
    return 0, "none"


def experience_points(job: NormalizedJob, cfg: VeyraConfig) -> tuple[int, str]:
    """First matching bucket, most favourable first:
    explicit_fresher → zero_to_two → preferred_3plus → stretch → entry_level_title_unstated → unstated."""
    pts = cfg.rules.fit.experience_points
    exp = job.experience
    lo, hi = exp.min_years, exp.max_years
    stated = lo is not None

    if exp.fresher_signals or job.is_internship or (stated and lo == 0 and hi is not None and hi <= 1):
        return pts.explicit_fresher, "explicit_fresher"
    if stated and lo == 0 and (hi is None or hi <= 2):
        return pts.zero_to_two, "zero_to_two"
    if stated and exp.requirement == "preferred" and lo >= 3:
        return pts.preferred_3plus, "preferred_3plus"
    if stated:
        # 1–2 years minimum, or ranges like 1–3. A hard 3+ requirement is rejected by the gate; it gets the
        # lowest bucket so a CSV row never shows it as a good experience fit.
        if lo < cfg.profile.experience.hard_reject_required_min_years:
            return pts.stretch, "stretch"
        return pts.preferred_3plus, "required_3plus"
    if job.level == "entry":
        return pts.entry_level_title_unstated, "entry_level_title_unstated"
    return pts.unstated, "unstated"


def skills_points(job: NormalizedJob, cfg: VeyraConfig) -> tuple[int, str, tuple[str, ...]]:
    sk = cfg.rules.fit.skills
    if not (job.raw.description_text or "").strip():
        return sk.no_description_points, "no JD", ("no_jd",)
    computed = min(sk.max_points, round_half_up(sk.max_points * job.skill_evidence_points / sk.saturation))
    basis = f"{job.skill_evidence_points:g} weighted hits / {sk.saturation}"
    if job.raw.description_is_partial:
        return (
            max(sk.partial_description_floor, computed),
            f"{basis} (partial JD, floor {sk.partial_description_floor})",
            ("partial_jd",),
        )
    return computed, basis, ()


def fit(job: NormalizedJob, cfg: VeyraConfig) -> FitResult:
    role, role_basis = role_points(job, cfg)
    experience, experience_basis = experience_points(job, cfg)
    skills, skills_basis, flags = skills_points(job, cfg)
    return FitResult(role, role_basis, experience, experience_basis, skills, skills_basis, flags)
