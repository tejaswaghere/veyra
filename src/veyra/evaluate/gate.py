"""Eligibility gate (HANDOFF §7): accept | review | reject, with every reason that fired.

Checks run in the §7 order and all of them are recorded; any hard reason → reject, else any review
reason → review, else accept. Each reason carries the text that triggered it, for `veyra explain`.
"""

from __future__ import annotations

from dataclasses import dataclass

from veyra.config import VeyraConfig
from veyra.models import Decision, NormalizedJob, RoleTier
from veyra.normalize.text import find_all, find_any, fold

# Hard rejects (§7 steps 1–7)
OUTSIDE_INDIA = "OUTSIDE_INDIA"
NON_TECHNICAL = "NON_TECHNICAL"
OFF_TARGET_ROLE = "OFF_TARGET_ROLE"
SENIORITY = "SENIORITY"
LEVEL = "LEVEL"
EXPERIENCE_REQUIRED = "EXPERIENCE_REQUIRED"
BATCH_MISMATCH = "BATCH_MISMATCH"
# Review reasons
MULTI_LEVEL_TITLE = "MULTI_LEVEL_TITLE"  # step 4: "Senior/Software Engineer"
LEVEL_REVIEW = "LEVEL_REVIEW"  # step 5: Engineer II, MTS, bank AS/Associate
EXPERIENCE_CONFLICT = "EXPERIENCE_CONFLICT"  # step 6: fresher markers + hard requirement
EXPERIENCE_PREFERRED = "EXPERIENCE_PREFERRED"  # step 6: "3+ years preferred" – not a fresher role
EXPERIENCE_IN_FULL_AD = "EXPERIENCE_IN_FULL_AD"  # step 6: snippet silent, Adzuna's full ad mentions "N years"
AMBIGUOUS_ROLE = "AMBIGUOUS_ROLE"  # step 8: ambiguous title without enough core-skill evidence

HARD = frozenset(
    {OUTSIDE_INDIA, NON_TECHNICAL, OFF_TARGET_ROLE, SENIORITY, LEVEL, EXPERIENCE_REQUIRED, BATCH_MISMATCH}
)


@dataclass(frozen=True)
class Reason:
    code: str
    evidence: str

    @property
    def hard(self) -> bool:
        return self.code in HARD


@dataclass(frozen=True)
class GateResult:
    decision: Decision
    reasons: tuple[Reason, ...]

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(r.code for r in self.reasons)


def core_skill_count(job: NormalizedJob, cfg: VeyraConfig) -> int:
    core = set(cfg.profile.skills.core)
    return sum(1 for s in job.skills_matched if s in core)


def _seniority_hit(title: str, cfg: VeyraConfig) -> str | None:
    """A seniority word outside any `seniority_exceptions` phrase ('staff' in 'member of technical staff')."""
    gates = cfg.rules.gates
    t = fold(title)
    exceptions = [m.span() for m in find_all(gates.seniority_exceptions, t)]
    for m in find_all(gates.seniority_reject, t):
        if not any(a <= m.start() < b for a, b in exceptions):
            return m.group(0)
    return None


def gate(job: NormalizedJob, cfg: VeyraConfig) -> GateResult:
    profile, gates = cfg.profile, cfg.rules.gates
    title = job.raw.title
    reasons: list[Reason] = []

    # 1. outside India: every location has a known non-India country. Remote-India locations carry
    #    country India and unscoped/worldwide remote carries none, so neither counts as foreign.
    if (
        profile.locations.reject_outside_india
        and job.locations
        and all(loc.country not in (None, "India") for loc in job.locations)
    ):
        reasons.append(Reason(OUTSIDE_INDIA, "; ".join(loc.raw for loc in job.locations)))

    # 2. non-technical title without a technical override token
    nt = find_any(gates.non_technical_reject, fold(title), whole_word=True)
    if nt and not find_any(gates.technical_override_tokens, fold(title)):
        reasons.append(Reason(NON_TECHNICAL, nt.group(0)))

    # 3. off-target technical field, or no role tier matched at all
    ot = find_any(gates.off_target_technical_reject, fold(title), whole_word=True)
    if ot:
        reasons.append(Reason(OFF_TARGET_ROLE, ot.group(0)))
    elif job.role_tier == RoleTier.NONE:
        reasons.append(Reason(OFF_TARGET_ROLE, f"no role tier matches '{job.title_clean}'"))

    # 4. seniority (multi-level alternations become review)
    senior = _seniority_hit(title, cfg)
    if senior:
        if job.multi_level and gates.multi_level_titles_review:
            reasons.append(Reason(MULTI_LEVEL_TITLE, title))
        else:
            reasons.append(Reason(SENIORITY, senior))

    # 5. level ladders
    if job.level == "reject":
        reasons.append(Reason(LEVEL, job.level_evidence or ""))
    elif job.level == "review":
        reasons.append(Reason(LEVEL_REVIEW, job.level_evidence or ""))

    # 6. hard experience requirement (fresher markers too → conflict → review); a high *preferred*
    #    minimum → review; a snippet that states nothing while the full ad mentions "N years" → review
    exp = job.experience
    hard_min = profile.experience.hard_reject_required_min_years
    if exp.requirement == "required" and exp.min_years is not None and exp.min_years >= hard_min:
        evidence = exp.evidence or ""
        if exp.conflict:
            reasons.append(
                Reason(EXPERIENCE_CONFLICT, f"{evidence} | fresher: {', '.join(exp.fresher_signals)}")
            )
        else:
            reasons.append(Reason(EXPERIENCE_REQUIRED, evidence))
    elif (
        exp.requirement == "preferred"
        and exp.min_years is not None
        and exp.min_years >= profile.experience.review_preferred_min_years
    ):
        reasons.append(Reason(EXPERIENCE_PREFERRED, exp.evidence or ""))
    elif exp.min_years is None and not exp.fresher_signals and job.raw.extra.get("full_ad_years"):
        years = job.raw.extra["full_ad_years"]
        reasons.append(Reason(EXPERIENCE_IN_FULL_AD, f"full ad mentions '{years} years' (Adzuna search)"))

    # 7. explicit graduation years that exclude my batch
    if gates.batch.enabled and job.batch_years and profile.candidate.batch_year not in job.batch_years:
        reasons.append(Reason(BATCH_MISMATCH, ", ".join(str(y) for y in job.batch_years)))

    # 8. ambiguous title needs core-skill evidence
    if job.role_tier == RoleTier.AMBIGUOUS:
        have = core_skill_count(job, cfg)
        need = cfg.rules.fit.ambiguous_skill_evidence_min_core
        if have < need:
            reasons.append(Reason(AMBIGUOUS_ROLE, f"'{job.role_match}' with {have}/{need} core skills"))

    if any(r.hard for r in reasons):
        decision = Decision.REJECT
    elif reasons:
        decision = Decision.REVIEW
    else:
        decision = Decision.ACCEPT
    return GateResult(decision, tuple(reasons))
