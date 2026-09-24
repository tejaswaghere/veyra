"""Core data types shared across the pipeline (HANDOFF §4)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal


class DatePrecision(StrEnum):
    EXACT = "exact"
    DAY = "day"
    RELATIVE = "relative"
    UNKNOWN = "unknown"


class SalaryKind(StrEnum):
    EXACT = "exact"
    RANGE = "range"
    ESTIMATED = "estimated"
    UNDISCLOSED = "undisclosed"


class RoleTier(StrEnum):
    PRIMARY = "primary"
    ADJACENT = "adjacent"
    BACKUP = "backup"
    AMBIGUOUS = "ambiguous"
    NONE = "none"


class Decision(StrEnum):
    ACCEPT = "accept"
    REVIEW = "review"
    REJECT = "reject"


class Band(StrEnum):
    STRONG = "strong"
    GOOD = "good"
    REVIEW = "review"
    BELOW = "below"


class UrgencyTier(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    STALE = "stale"
    UNKNOWN = "unknown"


class Completeness(StrEnum):
    FULL = "full"  # every open posting is listed, so absence implies closure
    SEARCH = "search"
    STREAM = "stream"


Level = Literal["entry", "review", "reject", "unknown"]
Remote = Literal["no", "india", "global", "unclear"]
SalaryPeriod = Literal["year", "month", "day", "hour"]


@dataclass(frozen=True)
class SalaryRaw:
    min: float | None
    max: float | None
    currency: str | None
    period: SalaryPeriod | None
    is_estimated: bool
    source_field: str


@dataclass(frozen=True)
class RawPosting:
    """Adapter output – no interpretation beyond field mapping."""

    source: str  # "workday:redhat" | "greenhouse:pubmatic" | "adzuna" | "email:linkedin"
    source_job_id: str
    title: str
    company_name: str | None
    company_id: str | None  # known for company-specific sources
    locations_raw: tuple[str, ...]
    url: str  # public posting page
    apply_url: str | None
    description_text: str | None  # plain text (HTML stripped); None if not fetched
    description_is_partial: bool  # e.g. Adzuna snippet
    published_at: datetime | None  # UTC
    published_precision: DatePrecision
    posted_relative_text: str | None  # Workday "Posted 3 Days Ago"
    salary_raw: SalaryRaw | None
    employment_type: str | None  # full_time | intern | contract | apprentice | None
    remote_hint: str | None
    requisition_id: str | None
    retrieved_at: datetime
    extra: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Location:
    raw: str
    city: str | None
    country: str | None
    tier: int | None
    remote: Remote


@dataclass(frozen=True)
class ExperienceReq:
    min_years: float | None
    max_years: float | None
    requirement: Literal["required", "preferred", "unspecified"]
    fresher_signals: tuple[str, ...]
    conflict: bool
    evidence: str | None


@dataclass(frozen=True)
class Salary:
    kind: SalaryKind
    min: float | None
    max: float | None
    currency: str | None
    period: str | None
    annual_inr_min: float | None
    annual_inr_max: float | None
    source_field: str | None


@dataclass(frozen=True)
class NormalizedJob:
    raw: RawPosting
    company_id: str | None
    company_display: str
    title_clean: str
    role_tier: RoleTier
    role_match: str | None
    level: Level
    level_evidence: str | None
    multi_level: bool
    locations: tuple[Location, ...]
    best_tier: int | None
    experience: ExperienceReq
    batch_years: tuple[int, ...]
    immediate_joiner: bool
    is_internship: bool
    has_ppo: bool
    skills_matched: tuple[str, ...]
    skills_gap: tuple[str, ...]
    skill_evidence_points: float
    salary: Salary
    canonical_url: str
    req_id_norm: str | None


@dataclass(frozen=True)
class Evaluation:
    decision: Decision
    reasons: tuple[str, ...]  # codes, e.g. SENIORITY, EXPERIENCE_REQUIRED, BATCH_MISMATCH
    fit_role: int
    fit_experience: int
    fit_skills: int
    fit: int
    pref_location: int
    pref_salary: int
    pref_company: int
    pref_program: int
    pref_availability: int
    preference: int
    urgency: UrgencyTier
    urgency_basis: Literal["published", "first_seen", "email", "unknown"]
    age_hours: float | None
    urgency_adj: int
    rank: int
    band: Band
    flags: tuple[str, ...]  # no_jd, remote_unclear, multi_level, stale, …


@dataclass
class SourceRef:
    source: str
    source_job_id: str
    url: str
    first_seen_at: datetime
    last_seen_at: datetime


@dataclass
class JobRecord:
    """One line in state/jobs.jsonl."""

    veyra_id: str  # "vy_" + sha1(identity_key)[:10], identity key fixed at creation
    company_id: str | None
    company_display: str
    title: str
    locations: list[str]
    best_tier: int | None
    canonical_url: str
    req_ids: list[str]
    published_at: datetime | None
    published_precision: DatePrecision
    first_seen_at: datetime
    last_seen_at: datetime
    sources: list[SourceRef]
    probable_duplicate_of: str | None
    status: Literal["open", "closed_suspected"]
    missing_full_runs: int
    description_hash: str | None
    # compact, JSON-native (evaluate.pipeline.to_last_eval): decision, band, fit, rank, reasons, flags,
    # fit_parts, pref_parts, role_tier, role_match, exp{min,max,requirement,evidence}, skills_matched,
    # skills_gap, salary_display, urgency_basis, is_internship, remote, evaluated_at, config_hash
    last_eval: dict[str, Any]
    notified_at: datetime | None
    baseline: bool


@dataclass
class SourceHealth:
    source: str
    status: Literal["ok", "partial", "failed", "skipped", "warn_zero"]
    retrieved: int
    passed_broad_filter: int
    enriched: int
    eligible: int
    new: int
    duration_s: float
    http_errors: int
    consecutive_failures: int
    last_success_at: datetime | None
    last_error: str | None
    recent_retrieved: list[int]  # last 7 runs
