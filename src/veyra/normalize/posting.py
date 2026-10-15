"""RawPosting → NormalizedJob: runs every M1 normaliser once (HANDOFF §1 'normalize')."""

from __future__ import annotations

from veyra.config import VeyraConfig
from veyra.config.models import Sources
from veyra.models import NormalizedJob, RawPosting
from veyra.normalize.batch import batch_years, immediate_joiner
from veyra.normalize.company import CompanyIndex
from veyra.normalize.experience import parse_experience
from veyra.normalize.levels import is_multi_level, title_level
from veyra.normalize.locations import parse_locations
from veyra.normalize.salary import normalize_salary, parse_salary_text
from veyra.normalize.skills import match_skills
from veyra.normalize.titles import clean_title, has_ppo, is_internship, role_tier
from veyra.normalize.urls import canonical_url, normalize_req_id

# Keyed by the (immutable) Sources object; the object is kept alongside so its id cannot be reused.
_INDEXES: dict[int, tuple[Sources, CompanyIndex]] = {}


def company_index(cfg: VeyraConfig) -> CompanyIndex:
    hit = _INDEXES.get(id(cfg.sources))
    if hit is None or hit[0] is not cfg.sources:
        hit = (cfg.sources, CompanyIndex(cfg.sources.companies))
        _INDEXES[id(cfg.sources)] = hit
    return hit[1]


def normalize_posting(raw: RawPosting, cfg: VeyraConfig) -> NormalizedJob:
    profile, gates = cfg.profile, cfg.rules.gates
    companies = company_index(cfg)
    company_id = raw.company_id or companies.resolve(raw.company_name)

    title_clean = clean_title(raw.title, gates)
    tier, role_match = role_tier(title_clean, profile.roles, raw.title)
    level, level_evidence = title_level(raw.title, company_id, gates)
    locations, best_tier = parse_locations(raw.locations_raw, profile.locations)

    jd = raw.description_text or ""
    title_and_jd = f"{raw.title}\n{jd}".strip()
    skills = match_skills(title_and_jd, profile.skills)
    skill_weights = cfg.rules.fit.skills
    evidence_points = (
        len(skills.core) * skill_weights.core_weight + len(skills.other) * skill_weights.other_weight
    )

    internship = is_internship(raw.title, raw.employment_type)
    salary_raw = raw.salary_raw or parse_salary_text(jd)

    return NormalizedJob(
        raw=raw,
        company_id=company_id,
        company_display=companies.display(company_id, raw.company_name),
        title_clean=title_clean,
        role_tier=tier,
        role_match=role_match,
        level=level,
        level_evidence=level_evidence,
        multi_level=is_multi_level(raw.title, gates),
        locations=locations,
        best_tier=best_tier,
        experience=parse_experience(
            title_and_jd,
            gates.experience,
            hard_reject_min_years=profile.experience.hard_reject_required_min_years,
        ),
        batch_years=batch_years(jd) if gates.batch.enabled else (),
        immediate_joiner=immediate_joiner(jd, gates.batch),
        is_internship=internship,
        has_ppo=has_ppo(raw.title, jd),
        skills_matched=skills.matched,
        skills_gap=skills.gap,
        skill_evidence_points=float(evidence_points),
        salary=normalize_salary(salary_raw),
        canonical_url=canonical_url(raw.url),
        req_id_norm=normalize_req_id(raw.requisition_id, workday=raw.source.startswith("workday:")),
    )
