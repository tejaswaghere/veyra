"""Local-only candidate evidence. The scheduled pipeline never opens this file."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError, field_validator, model_validator

from veyra.config.models import YearMonth

Text = Annotated[str, Field(min_length=1)]
Months = Annotated[int, Field(ge=0)]
Money = Annotated[int, Field(ge=0)]
Review = Literal["unconfirmed", "reported", "confirmed"]
SkillState = Literal["verified", "familiar", "learning", "desired", "absent", "unknown"]


class PrivateModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        hide_input_in_errors=True,
        allow_inf_nan=False,
        strict=True,
        frozen=True,
    )


class Evidence(PrivateModel):
    source: Text
    review: Review = "unconfirmed"


class Claim(Evidence):
    text: Text
    technologies: list[Text] = []


class Education(Evidence):
    university: Text
    degree: Text
    branch: Text
    start: YearMonth
    expected_graduation: YearMonth
    cgpa: Decimal | None = Field(default=None, ge=0)
    scale: Decimal | None = Field(default=None, gt=0)
    grade_source: Text | None = None
    after_semesters: int | None = Field(default=None, gt=0)
    active_backlogs: int | None = Field(default=None, ge=0)
    enrolled: bool | None = None
    coursework: list[Text] = []

    @field_validator("cgpa", "scale", mode="before")
    @classmethod
    def numeric_grade(cls, value):
        return Decimal(value) if type(value) is int else value

    @model_validator(mode="after")
    def check_academics(self) -> Self:
        if self.start > self.expected_graduation:
            raise ValueError("education dates out of order")
        if self.cgpa is not None and (
            not self.grade_source or (self.scale is not None and self.cgpa > self.scale)
        ):
            raise ValueError("invalid grade or missing provenance")
        return self


class Employment(Evidence):
    employer: Text
    title: Text
    kind: Literal["internship", "professional"]
    start: YearMonth
    end: YearMonth | None = None
    claims: dict[Text, Claim] = {}

    @model_validator(mode="after")
    def check_dates(self) -> Self:
        if self.end is not None and self.start > self.end:
            raise ValueError("employment dates out of order")
        return self


class Skill(Evidence):
    state: SkillState
    proficiency: Literal["basic", "intermediate", "advanced"] | None = None

    @model_validator(mode="after")
    def check_skill(self) -> Self:
        if self.state == "verified" and self.review != "confirmed":
            raise ValueError("verified skill needs confirmation")
        if self.proficiency and self.state in {"absent", "unknown", "desired"}:
            raise ValueError("unsupported proficiency")
        return self


class Project(Evidence):
    name: Text
    status: Literal["planned", "ongoing", "completed", "unconfirmed"]
    description: Text | None = None
    repository: HttpUrl | None = None
    contributions: dict[Text, Claim] = {}
    questions: list[Text] = []


class Availability(Evidence):
    internship_from: YearMonth | None = None
    internship_months: int | None = Field(default=None, gt=0)
    full_time_internship: bool | None = None
    onsite: bool | None = None
    full_time_from: YearMonth | None = None
    university_declaration: bool | None = None
    returning_to_study: bool | None = None


class Preferences(Evidence):
    primary: list[Text]
    adjacent: list[Text] = []
    backup: list[Text] = []
    responsibilities: list[Text] = []
    technologies: list[Text] = []
    locations: list[Text]
    salary_preferred_inr_year: Money | None = None
    salary_strong_inr_year: Money | None = None
    paid_preferred: bool | None = None
    indicative_inr_month: Money | None = None
    flexible_for: list[Text] = []
    hard_minimum_inr_month: Money | None = None
    unpaid_allowed: bool | None = None
    service_bond_limit_months: Months | None = None
    relocation_restrictions: list[Text] | None = None
    dealbreakers: list[Text] = []

    @model_validator(mode="after")
    def check_salary(self) -> Self:
        if self.salary_strong_inr_year is not None and self.salary_strong_inr_year < (
            self.salary_preferred_inr_year or 0
        ):
            raise ValueError("salary preferences out of order")
        return self


class CandidateProfile(PrivateModel):
    version: Literal[2]
    as_of: date
    # Generation is deliberately disabled until a reviewed-master workflow exists.
    approved_for_generation: Literal[False]
    sources: dict[Text, Text]
    education: Education
    availability: Availability
    preferences: Preferences
    employment: dict[Text, Employment]
    # Only confirmed totals. Never add inclusive month ranges or assume zero.
    internship_months: Months | None = None
    professional_months: Months | None = None
    months_source: Text | None = None
    skills: dict[Text, Skill]
    projects: dict[Text, Project]
    certifications: dict[Text, Claim] = {}
    achievements: dict[Text, Claim] = {}

    @field_validator("as_of", mode="before")
    @classmethod
    def parse_date(cls, value):
        return date.fromisoformat(value) if isinstance(value, str) else value

    @model_validator(mode="after")
    def check_evidence(self) -> Self:
        facts = [
            self.education,
            self.availability,
            self.preferences,
            *self.skills.values(),
            *self.employment.values(),
            *self.projects.values(),
            *self.certifications.values(),
            *self.achievements.values(),
        ]
        for job in self.employment.values():
            facts.extend(job.claims.values())
        for project in self.projects.values():
            facts.extend(project.contributions.values())
        references = {item.source for item in facts}
        if self.education.grade_source:
            references.add(self.education.grade_source)
        if self.months_source:
            references.add(self.months_source)
        if references - self.sources.keys():
            raise ValueError("unknown evidence source")
        totals = self.internship_months is not None or self.professional_months is not None
        if totals and not self.months_source:
            raise ValueError("totals require a source")
        if len({key.casefold() for key in self.skills}) != len(self.skills):
            raise ValueError("duplicate skill")
        return self

    def confirmed_skills(self) -> frozenset[str]:
        return frozenset(k.casefold() for k, skill in self.skills.items() if skill.state == "verified")

    def confirmed_contributions(self) -> dict[tuple[str, str], str]:
        return {
            (project_id, claim_id): claim.text
            for project_id, project in self.projects.items()
            if project.status == "completed" and project.review == "confirmed"
            for claim_id, claim in project.contributions.items()
            if claim.review == "confirmed"
        }


class ProfileError(Exception):
    """Only safe, fixed messages may cross the CLI boundary."""


class _Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise ProfileError("Duplicate mapping key in private profile.")
        return result


_Loader.add_constructor("tag:yaml.org,2002:float", lambda loader, node: Decimal(node.value))


def load_candidate(path: Path) -> CandidateProfile:
    try:
        data = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=_Loader)
        return CandidateProfile.model_validate(data)
    except ValidationError as exc:
        # Even locations can contain user-supplied identifiers. Only expose schema fields.
        fields = sorted(
            {
                loc[0]
                for err in exc.errors(include_input=False, include_context=False)
                if (loc := err["loc"]) and loc[0] in CandidateProfile.model_fields
            }
        )
        section = ", ".join(fields) or "root"
        raise ProfileError(f"Private profile invalid ({exc.error_count()} errors in {section}).") from None
    except (OSError, yaml.YAMLError, ArithmeticError, ValueError, TypeError, RecursionError):
        raise ProfileError("Cannot read private profile. Check file and YAML syntax.") from None
