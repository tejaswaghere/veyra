"""Pydantic models for config/profile.yaml, config/rules.yaml and config/sources.yaml (HANDOFF §3).

Every model forbids unknown keys. Single-file rules from §3.4 live here as validators;
cross-file rules live in `veyra.config.validate`.
"""

from __future__ import annotations

import re
from itertools import pairwise
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator


def _compile(pattern: str) -> str:
    try:
        re.compile(pattern)
    except re.error as e:
        raise ValueError(f"invalid regex {pattern!r}: {e}") from e
    return pattern


def _check_timezone(name: str) -> str:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ValueError(f"unknown timezone {name!r}") from e
    return name


Regex = Annotated[str, AfterValidator(_compile)]
Slug = Annotated[str, Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
YearMonth = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
LevelOutcome = Literal["entry", "review", "reject"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------- profile.yaml


class Candidate(StrictModel):
    batch_year: int = Field(ge=2000, le=2100)
    graduation: YearMonth
    available_fulltime_from: YearMonth
    open_to_internships: bool
    internship_available_from: YearMonth | None = None


class Roles(StrictModel):
    primary: list[Regex] = Field(min_length=1)
    adjacent: list[Regex]
    backup: list[Regex]
    ambiguous: list[Regex]
    # Programme titles that name no role ("Apprentice Hiring for 2026-2027"): matched against the raw title,
    # only when no tier matched → ambiguous (review unless the JD shows core skills).
    programme: list[Regex] = []
    include_backup_roles: bool


class Skills(StrictModel):
    core: list[str] = Field(min_length=1)
    other: list[str]
    watch: list[str]
    aliases: dict[str, list[Regex]] = {}

    @model_validator(mode="after")
    def _aliases_known(self) -> Skills:
        known = {*self.core, *self.other, *self.watch}
        unknown = sorted(set(self.aliases) - known)
        if unknown:
            raise ValueError(f"skills.aliases for skills not in core/other/watch: {', '.join(unknown)}")
        return self


class ExperienceProfile(StrictModel):
    target_max_years: int = Field(ge=0)
    hard_reject_required_min_years: int = Field(ge=1)
    review_preferred_min_years: int = Field(ge=1)

    @model_validator(mode="after")
    def _order(self) -> ExperienceProfile:
        if self.hard_reject_required_min_years <= self.target_max_years:
            raise ValueError("hard_reject_required_min_years must be greater than target_max_years")
        if self.review_preferred_min_years <= self.target_max_years:
            raise ValueError("review_preferred_min_years must be greater than target_max_years")
        return self


class LocationTier(StrictModel):
    label: str
    bonus: int
    match: list[Regex] = Field(min_length=1)


class Locations(StrictModel):
    tiers: dict[int, LocationTier] = Field(min_length=1)
    remote_india_tier: int
    remote_unscoped_tier: int
    reject_outside_india: bool

    @model_validator(mode="after")
    def _tiers(self) -> Locations:
        ordered = sorted(self.tiers)
        for prev, cur in pairwise(ordered):
            if self.tiers[cur].bonus > self.tiers[prev].bonus:
                raise ValueError(
                    f"location tier bonuses must be non-increasing by tier: tier {cur} bonus "
                    f"{self.tiers[cur].bonus} > tier {prev} bonus {self.tiers[prev].bonus}"
                )
        for name in ("remote_india_tier", "remote_unscoped_tier"):
            if getattr(self, name) not in self.tiers:
                raise ValueError(f"{name}={getattr(self, name)} is not a defined tier")
        return self


class SalaryPrefs(StrictModel):
    enabled: bool
    mode: Literal["preference"]
    currency: Literal["INR"]
    minimum_preference: int = Field(ge=0)
    strong_preference: int = Field(ge=0)
    bonus_at_minimum: int
    bonus_at_strong: int
    below_minimum_penalty: int
    undisclosed_bonus: int
    use_estimated: Literal[False]
    score_internship_stipends: bool

    @model_validator(mode="after")
    def _order(self) -> SalaryPrefs:
        if self.strong_preference < self.minimum_preference:
            raise ValueError("salary.strong_preference must be >= salary.minimum_preference")
        return self


class Profile(StrictModel):
    version: Literal[1]
    candidate: Candidate
    roles: Roles
    skills: Skills
    experience: ExperienceProfile
    locations: Locations
    salary: SalaryPrefs


# ---------------------------------------------------------------- rules.yaml


class BankLadder(StrictModel):
    companies: list[Slug]
    titles: dict[Regex, LevelOutcome]


class LevelLadders(StrictModel):
    roman: dict[Regex, LevelOutcome]
    mts_style: dict[Regex, LevelOutcome]
    bank: BankLadder


class ExperienceMarkers(StrictModel):
    preferred_markers: list[Regex]
    required_markers: list[Regex]
    fresher_markers: list[Regex]


class BatchRules(StrictModel):
    enabled: bool
    immediate_joiner_markers: list[Regex]


class Gates(StrictModel):
    seniority_reject: list[Regex]
    seniority_exceptions: list[Regex]
    multi_level_titles_review: bool
    entry_level_title_tokens: list[Regex]
    non_technical_reject: list[Regex]
    off_target_technical_reject: list[Regex]
    technical_override_tokens: list[Regex]
    level_ladders: LevelLadders
    experience: ExperienceMarkers
    batch: BatchRules


class RolePoints(StrictModel):
    primary: int = Field(ge=0)
    adjacent: int = Field(ge=0)
    backup: int = Field(ge=0)
    ambiguous: int = Field(ge=0)
    ambiguous_with_skill_evidence: int = Field(ge=0)

    @model_validator(mode="after")
    def _order(self) -> RolePoints:
        if not self.primary > self.adjacent > self.backup:
            raise ValueError("role_points must satisfy primary > adjacent > backup")
        if not self.ambiguous <= self.ambiguous_with_skill_evidence <= self.adjacent:
            raise ValueError(
                "role_points must satisfy ambiguous <= ambiguous_with_skill_evidence <= adjacent"
            )
        return self


class ExperiencePoints(StrictModel):
    explicit_fresher: int = Field(ge=0)
    zero_to_two: int = Field(ge=0)
    entry_level_title_unstated: int = Field(ge=0)
    unstated: int = Field(ge=0)
    stretch: int = Field(ge=0)
    preferred_3plus: int = Field(ge=0)

    def max_points(self) -> int:
        return max(self.model_dump().values())


class SkillPoints(StrictModel):
    max_points: int = Field(ge=0)
    core_weight: int = Field(ge=0)
    other_weight: int = Field(ge=0)
    saturation: int = Field(ge=1)
    no_description_points: int = Field(ge=0)
    partial_description_floor: int = Field(ge=0)

    @model_validator(mode="after")
    def _bounds(self) -> SkillPoints:
        for name in ("no_description_points", "partial_description_floor"):
            if getattr(self, name) > self.max_points:
                raise ValueError(f"skills.{name} must be <= skills.max_points")
        return self


class Fit(StrictModel):
    role_points: RolePoints
    ambiguous_skill_evidence_min_core: int = Field(ge=0)
    experience_points: ExperiencePoints
    skills: SkillPoints

    @model_validator(mode="after")
    def _sums_to_100(self) -> Fit:
        total = self.role_points.primary + self.experience_points.max_points() + self.skills.max_points
        if total != 100:
            raise ValueError(
                "role_points.primary + max(experience_points) + skills.max_points must equal 100 "
                f"(got {total})"
            )
        return self


class Preference(StrictModel):
    cap_min: int
    cap_max: int
    internship_ppo_bonus: int
    immediate_joiner_penalty: int = Field(le=0)

    @model_validator(mode="after")
    def _caps(self) -> Preference:
        if not -20 <= self.cap_min < 0 < self.cap_max <= 20:
            raise ValueError("preference caps must satisfy -20 <= cap_min < 0 < cap_max <= 20")
        return self


class UrgencyHours(StrictModel):
    high: int = Field(gt=0)
    medium: int = Field(gt=0)
    low: int = Field(gt=0)

    @model_validator(mode="after")
    def _order(self) -> UrgencyHours:
        if not self.high < self.medium < self.low:
            raise ValueError("urgency.hours must satisfy high < medium < low")
        return self


class UrgencyAdjust(StrictModel):
    high: int
    medium: int
    low: int
    stale: int
    unknown: int


class Urgency(StrictModel):
    hours: UrgencyHours
    adjust: UrgencyAdjust


class Bands(StrictModel):
    strong: int = Field(ge=0, le=100)
    good: int = Field(ge=0, le=100)
    review: int = Field(ge=0, le=100)
    # Highest band for a job whose experience is unknown because only a snippet (or no JD) was seen.
    unverified_experience_max: Literal["strong", "good", "review"]

    @model_validator(mode="after")
    def _order(self) -> Bands:
        if not self.strong > self.good > self.review:
            raise ValueError("bands must satisfy strong > good > review")
        return self


class Digest(StrictModel):
    top_n: int = Field(ge=0)
    compact_good_max: int = Field(ge=0)
    review_max: int = Field(ge=0)
    attach_csv: bool
    send_when_empty: bool
    timezone: Annotated[str, AfterValidator(_check_timezone)]
    show_gaps: bool


class Rules(StrictModel):
    version: Literal[1]
    gates: Gates
    fit: Fit
    preference: Preference
    urgency: Urgency
    bands: Bands
    ordering: Literal["band_then_rank", "rank"]
    digest: Digest


# ---------------------------------------------------------------- sources.yaml


class HttpCfg(StrictModel):
    user_agent: str = Field(min_length=1)
    timeout_seconds: float = Field(gt=0)
    per_host_min_interval_seconds: float = Field(ge=1.0)  # §15 rule 8: polite traffic
    max_retries: int = Field(ge=0, le=5)


class GreenhouseCfg(StrictModel):
    enabled: bool
    fetch_pay_transparency: bool = False


class LeverCfg(StrictModel):
    enabled: bool


class AshbyCfg(StrictModel):
    enabled: bool


class JibeCfg(StrictModel):
    enabled: bool
    page_limit: int = Field(ge=1)
    max_pages: int = Field(ge=1)


class WorkdayCfg(StrictModel):
    enabled: bool
    page_size: int = Field(ge=1, le=20)  # Workday silently returns nothing above 20
    max_pages_full: int = Field(ge=1)
    max_pages_per_query: int = Field(ge=1)
    max_detail_fetches_per_company: int = Field(ge=0)
    global_backoff_seconds: float = Field(ge=0)
    # Extra searches run at every `mode: search` company, so graduate/trainee programmes are found even when
    # their titles miss the company's own search_texts. `mode: full` already lists every India job.
    early_career_search_texts: list[str] = []
    early_career_max_pages: int = Field(default=1, ge=1)  # Workday search is fuzzy: real matches rank first


class AdzunaBudget(StrictModel):
    per_day: int = Field(ge=0)
    per_week: int = Field(ge=0)
    per_month: int = Field(ge=0)

    @model_validator(mode="after")
    def _order(self) -> AdzunaBudget:
        if not self.per_day <= self.per_week <= self.per_month:
            raise ValueError("adzuna.budget must satisfy per_day <= per_week <= per_month")
        return self


class AdzunaExperienceCheck(StrictModel):
    """Phrase searches ("5 years") over Adzuna's full-text index: the API returns only a snippet, but its
    search reads the whole ad, so a job found by a phrase search mentions those years somewhere."""

    enabled: bool
    years: list[int] = Field(min_length=1)  # each becomes one `what_phrase="N years"` search per city
    max_pages_per_phrase: int = Field(ge=1)
    max_calls: int = Field(ge=0)  # per run, after the role queries; also bounded by the call budget

    @field_validator("years")
    @classmethod
    def _years(cls, v: list[int]) -> list[int]:
        if any(n < 1 for n in v):
            raise ValueError("experience_check.years must be ≥ 1")
        return sorted(set(v))


class AdzunaCfg(StrictModel):
    enabled: bool
    country: str = Field(pattern=r"^[a-z]{2}$")
    max_days_old: int = Field(ge=1)
    results_per_page: int = Field(ge=1, le=50)
    budget: AdzunaBudget
    what: list[str] = Field(min_length=1)
    where: list[str] = Field(min_length=1)
    experience_check: AdzunaExperienceCheck
    verification_reserve: int = Field(default=0, ge=0, exclude_if=lambda n: n == 0)


class EmailParserCfg(StrictModel):
    enabled: bool
    senders: list[str] = Field(min_length=1)


class EmailAlertsCfg(StrictModel):
    enabled: bool
    imap_host: str
    mailbox: str
    lookback_days: int = Field(ge=1)
    parsers: dict[Literal["linkedin"], EmailParserCfg]


class SourcesToggles(StrictModel):
    greenhouse: GreenhouseCfg
    lever: LeverCfg
    ashby: AshbyCfg
    jibe: JibeCfg
    workday: WorkdayCfg
    adzuna: AdzunaCfg
    email_alerts: EmailAlertsCfg


class WorkdaySource(StrictModel):
    type: Literal["workday"]
    host: str = Field(min_length=1)
    tenant: str = Field(min_length=1)
    site: str = Field(min_length=1)
    mode: Literal["full", "search"]
    search_texts: list[str] = []

    @model_validator(mode="after")
    def _search_texts(self) -> WorkdaySource:
        if self.mode == "search" and not [s for s in self.search_texts if s.strip()]:
            raise ValueError("workday mode: search requires non-empty search_texts")
        return self


class GreenhouseSource(StrictModel):
    type: Literal["greenhouse"]
    board: str = Field(min_length=1)


class LeverSource(StrictModel):
    type: Literal["lever"]
    site: str = Field(min_length=1)


class AshbySource(StrictModel):
    type: Literal["ashby"]
    org: str = Field(min_length=1)  # jobs.ashbyhq.com/<org>


class JibeSource(StrictModel):
    type: Literal["jibe"]
    base: str = Field(pattern=r"^https://[^\s/]+$")


class NoSource(StrictModel):
    type: Literal["none"]


CompanySource = Annotated[
    WorkdaySource | GreenhouseSource | LeverSource | AshbySource | JibeSource | NoSource,
    Field(discriminator="type"),
]


class Company(StrictModel):
    id: Slug
    name: str = Field(min_length=1)
    aliases: list[str] = Field(min_length=1)
    category: str = Field(pattern=r"^[a-z][a-z0-9_]*$")  # reporting/labels only – never scored
    boost: int = Field(ge=0, le=3)
    enabled: bool
    source: CompanySource


class Sources(StrictModel):
    version: Literal[1]
    http: HttpCfg
    sources: SourcesToggles
    companies: list[Company] = []

    @model_validator(mode="after")
    def _unique_ids(self) -> Sources:
        ids = [c.id for c in self.companies]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"duplicate company ids: {', '.join(dupes)}")
        return self
