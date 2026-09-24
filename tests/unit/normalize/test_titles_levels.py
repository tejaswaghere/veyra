"""Titles, role tiers and level ladders (HANDOFF §13 'Titles and levels (all ladder cases)')."""

from __future__ import annotations

import pytest

from veyra.config import VeyraConfig
from veyra.models import RoleTier
from veyra.normalize.levels import is_multi_level, title_level
from veyra.normalize.titles import clean_title, has_ppo, is_internship, role_tier


def tier(title: str, cfg: VeyraConfig) -> RoleTier:
    return role_tier(clean_title(title, cfg.rules.gates), cfg.profile.roles)[0]


@pytest.mark.parametrize(
    ("title", "clean"),
    [
        ("AI/ML Intern – 6 months, PPO", "ai/ml"),
        ("AI/ML Intern (6 months, PPO)", "ai/ml"),
        ("Senior Data Scientist", "data scientist"),
        ("Engineer III – Backend", "engineer - backend"),
        ("Software Engineer I", "software engineer"),
        ("SDE-2", "sde"),
        ("Trainee – Associate Software Engineer", "associate software engineer"),
        ("Apprentice – Data Analytics", "data analytics"),
        ("Member of Technical Staff", "member of technical staff"),  # 'staff' kept inside the exception
        ("Graduate Engineer Trainee – Software", "graduate engineer - software"),
        ("Machine Learning Engineer (Full-time, 2027 batch)", "machine learning engineer"),
    ],
)
def test_clean_title(title: str, clean: str, cfg: VeyraConfig) -> None:
    assert clean_title(title, cfg.rules.gates) == clean


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        # primary
        ("Machine Learning Engineer", RoleTier.PRIMARY),
        ("ML Engineer", RoleTier.PRIMARY),
        ("AI/ML Intern – 6 months, PPO", RoleTier.PRIMARY),  # internship takes the tier of its stem
        ("Senior Data Scientist", RoleTier.PRIMARY),  # role tier ignores seniority (the gate handles it)
        ("Computer Vision Engineer", RoleTier.PRIMARY),
        ("NLP Engineer", RoleTier.PRIMARY),
        ("LLM Engineer", RoleTier.PRIMARY),
        ("GenAI Developer", RoleTier.PRIMARY),
        ("Applied Scientist", RoleTier.PRIMARY),
        ("Senior/Software Engineer (AI agents)", RoleTier.PRIMARY),
        # adjacent
        ("Software Engineer – Python", RoleTier.ADJACENT),
        ("Python Backend Developer", RoleTier.ADJACENT),
        ("Back-End Engineer", RoleTier.ADJACENT),
        ("SDE-1", RoleTier.ADJACENT),
        ("Data Engineer", RoleTier.ADJACENT),
        ("Trainee – Associate Software Engineer", RoleTier.ADJACENT),
        ("Associate – Software Engineer", RoleTier.ADJACENT),
        ("Engineer III – Backend", RoleTier.ADJACENT),
        # backup
        ("Data Analyst", RoleTier.BACKUP),
        ("Apprentice – Data Analytics", RoleTier.BACKUP),
        ("BI Developer", RoleTier.BACKUP),
        ("Business Intelligence Analyst", RoleTier.BACKUP),
        # ambiguous
        ("Associate Engineer", RoleTier.AMBIGUOUS),
        ("Graduate Engineer Trainee – Software", RoleTier.AMBIGUOUS),
        ("Member of Technical Staff", RoleTier.AMBIGUOUS),
        ("Technology Analyst", RoleTier.AMBIGUOUS),
        ("Full Stack Developer", RoleTier.AMBIGUOUS),
        ("ASIC Verification Engineer – New College Grad", RoleTier.AMBIGUOUS),  # gate rejects it, not tiering
        # none
        ("Customer Support Executive", RoleTier.NONE),
        ("Account Executive", RoleTier.NONE),
        ("Chartered Accountant", RoleTier.NONE),
    ],
)
def test_role_tier(title: str, expected: RoleTier, cfg: VeyraConfig) -> None:
    assert tier(title, cfg) == expected


def test_backup_roles_can_be_switched_off(cfg: VeyraConfig) -> None:
    roles = cfg.profile.roles.model_copy(update={"include_backup_roles": False})
    assert (
        role_tier(clean_title("Data Analyst", cfg.rules.gates), roles)[0] == RoleTier.AMBIGUOUS
    )  # \banalyst\b
    assert role_tier(clean_title("Reporting Analyst", cfg.rules.gates), roles)[0] == RoleTier.AMBIGUOUS


@pytest.mark.parametrize(
    ("title", "company", "level"),
    [
        # roman / numeric ladder
        ("Software Engineer I", None, "entry"),
        ("Software Engineer 1", None, "entry"),
        ("SDE-1", None, "entry"),
        ("Software Engineer II", None, "review"),
        ("SDE 2", None, "review"),
        ("Engineer III – Backend", None, "reject"),
        ("Software Engineer IV", None, "reject"),
        ("Data Scientist V", None, "reject"),
        ("Software Engineer In Test", None, "unknown"),  # "In" is not a numeral
        # MTS-style ladder
        ("AMTS", None, "entry"),
        ("Associate Member of Technical Staff", None, "review"),  # MTS phrase present → review
        ("MTS – Backend", None, "review"),
        ("Member of Technical Staff", None, "review"),
        ("SMTS, Cloud", None, "reject"),
        ("LMTS", None, "reject"),
        ("PMTS", None, "reject"),
        # bank ladder (bank companies only; takes precedence over entry tokens)
        ("Graduate Analyst", "barclays", "entry"),
        ("Analyst – Software Engineering", "citi", "entry"),
        ("Backend Developer, AS", "deutsche-bank", "review"),
        ("Associate – Software Engineer", "barclays", "review"),
        ("AVP – Data Engineering", "citi", "reject"),
        ("Assistant Vice President, Analytics", "hsbc", "reject"),
        ("VP, Software Engineering", "ubs", "reject"),
        ("Director – Technology", "bny", "reject"),
        ("AVP – Analyst", "barclays", "reject"),  # most severe wins within a ladder
        ("Associate Software Engineer", "barclays", "review"),  # bank ladder beats the entry token
        # entry-level title tokens (non-bank)
        ("Associate Software Engineer", "redhat", "entry"),
        ("Associate Engineer", None, "entry"),
        ("Graduate Engineer Trainee – Software", None, "entry"),
        ("Junior Python Developer", None, "entry"),
        ("Jr. Data Analyst", None, "entry"),
        ("Software Engineer, Early Career", None, "entry"),
        ("New Grad Software Engineer", None, "entry"),
        # nothing applies
        ("Machine Learning Engineer", None, "unknown"),
        ("Analyst", None, "unknown"),  # bank ladder only applies to bank companies
    ],
)
def test_title_level(title: str, company: str | None, level: str, cfg: VeyraConfig) -> None:
    got, evidence = title_level(title, company, cfg.rules.gates)
    assert got == level
    assert (evidence is None) == (level == "unknown")


@pytest.mark.parametrize(
    ("title", "multi"),
    [
        ("Senior/Software Engineer (AI agents)", True),
        ("Principal/Senior/Software Engineer", True),
        ("Software Engineer/Senior Software Engineer", True),
        ("Sr./Lead Data Scientist", False),  # every option is senior
        ("AI/ML Senior Engineer", False),  # the slash is not a level alternation
        ("AI/ML Engineer", False),
        ("Senior Software Engineer", False),
    ],
)
def test_multi_level(title: str, multi: bool, cfg: VeyraConfig) -> None:
    assert is_multi_level(title, cfg.rules.gates) is multi


@pytest.mark.parametrize(
    ("title", "employment_type", "expected"),
    [
        ("AI/ML Intern – 6 months, PPO", None, True),
        ("Software Engineering Internship", None, True),
        ("Apprentice – Data Analytics", None, True),
        ("Data Science", "intern", True),
        ("Graduate Engineer Trainee", None, False),  # trainee programmes are full-time
        ("Internal Tools Engineer", None, False),
    ],
)
def test_is_internship(title: str, employment_type: str | None, expected: bool) -> None:
    assert is_internship(title, employment_type) is expected


def test_has_ppo() -> None:
    assert has_ppo("AI/ML Intern – 6 months, PPO")
    assert has_ppo(None, "Top performers receive a pre-placement offer.")
    assert has_ppo("Intern", "Possibility of conversion to full-time based on performance")
    assert not has_ppo("Software Engineer", "We offer competitive pay and upward mobility.")
