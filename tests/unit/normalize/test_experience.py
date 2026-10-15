"""Experience parsing (HANDOFF §13: golden sentences + false-positive traps; §7 rules)."""

from __future__ import annotations

import pytest

from veyra.config import VeyraConfig
from veyra.normalize.experience import parse_experience


def parse(text: str | None, cfg: VeyraConfig):
    return parse_experience(
        text,
        cfg.rules.gates.experience,
        hard_reject_min_years=cfg.profile.experience.hard_reject_required_min_years,
    )


@pytest.mark.parametrize(
    ("text", "min_years", "max_years", "requirement"),
    [
        # golden-case sentences (§13 table)
        ("Minimum 3 years of experience required.", 3, None, "required"),  # case 5
        ("3+ years of experience preferred.", 3, None, "preferred"),  # case 6
        ("3+ years preferred in production ML.", 3, None, "preferred"),
        ("Experience: 0–2 yrs in Python backend development.", 0, 2, "required"),  # case 2
        ("0-2 years of experience with Python and SQL.", 0, 2, "required"),  # cases 4, 30
        ("We are looking for 1–3 yrs of experience in ML.", 1, 3, "required"),  # case 3
        # §7 pattern list
        ("5+ yrs experience building services", 5, None, "required"),
        ("2 to 4 years of relevant experience", 2, 4, "required"),
        ("At least 2 years of professional experience.", 2, None, "required"),
        ("Requires 4 years of experience in Java.", 4, None, "required"),
        ("Experience: 2.5 years", 2.5, None, "required"),
        ("Three years of experience with AWS is a plus.", 3, None, "preferred"),
        ("Must have 2-4 years experience.", 2, 4, "required"),
        ("Ideally 1-2 yrs exp in data pipelines.", 1, 2, "preferred"),
        ("Bonus: 3 years of experience in Kubernetes", 3, None, "preferred"),
        ("0-1 years experience (freshers welcome)", 0, 1, "required"),
        # nearest marker decides when both appear in one sentence
        ("3+ years of experience preferred; must know Python.", 3, None, "preferred"),
        ("Must have 3+ years of experience; Kubernetes is a plus.", 3, None, "required"),
        # no 'experience' word, but the shape says experience (real Adzuna / Workday snippets)
        ("Associate Data Scientist · Mumbai · 3-5 years · ₹15-20 LPA", 3, 5, "required"),
        ("Required Qualifications • 3-5 years in conversational AI, NLP engineering", 3, 5, "required"),
        ("Job Description: 8 years in Data Science, ML, or Applied Analytics.", 8, None, "required"),
        ("The mandatory requirements are 3 years of Python, advanced SQL", 3, None, "required"),
        ("Mandatory Skills Python: 5 years; Django / FastAPI", 5, None, "required"),
        ("AI Developer - Bangalore/Pune - (6 to 10yrs) Shift Timing : EST", 6, 10, "required"),
        ("Python 4+ years, SQL", 4, None, "required"),
    ],
)
def test_statements(text: str, min_years, max_years, requirement: str, cfg: VeyraConfig) -> None:
    exp = parse(text, cfg)
    assert (exp.min_years, exp.max_years, exp.requirement) == (min_years, max_years, requirement)
    assert exp.evidence


@pytest.mark.parametrize(
    "text",
    [
        "Founded 25 years ago, we have 5 years of history in fintech.",  # §13 trap
        "B.E. / B.Tech (4-year degree) in Computer Science.",  # §13 trap
        "A 4 year degree in engineering is required.",
        "Candidates must be at least 18 years old.",
        "We have been in business for over 20 years.",
        "The program runs for 2 years and pays a stipend.",  # no experience wording nearby
        "Our company, with 30 years of excellence, is hiring freshers with strong experience in Python.",
        "Selected candidates must sign a 2 years bond with the company.",
        "Service agreement: 2 years.",
        "B.Tech graduates who completed 4 years of study in CS.",
        "Founded 12 years ago in Pune.",
        "",
    ],
)
def test_traps_yield_no_statement(text: str, cfg: VeyraConfig) -> None:
    exp = parse(text, cfg)
    assert exp.requirement == "unspecified"
    assert exp.min_years is None


def test_lowest_required_minimum_wins(cfg: VeyraConfig) -> None:
    text = (
        "Requirements:\n"
        "• 5+ years of experience in distributed systems is a plus.\n"
        "• Minimum 2 years of experience in Python.\n"
        "• 4 years of experience with SQL."
    )
    exp = parse(text, cfg)
    assert (exp.min_years, exp.requirement) == (2, "required")
    assert exp.evidence == "Minimum 2 years of experience in Python."


def test_preferred_only_when_nothing_required(cfg: VeyraConfig) -> None:
    exp = parse("Experience with PyTorch is nice to have. 3+ years preferred.", cfg)
    assert (exp.min_years, exp.requirement) == (3, "preferred")


def test_fresher_signals(cfg: VeyraConfig) -> None:
    exp = parse("Graduate Trainee programme for freshers. Campus hires welcome; internal mobility.", cfg)
    assert exp.fresher_signals == ("graduate trainee", "freshers", "campus")  # 'internal' is not 'intern'
    assert not exp.conflict
    assert parse("0-1 years experience", cfg).fresher_signals == ("0-1 years",)


def test_conflict_fresher_and_hard_requirement(cfg: VeyraConfig) -> None:
    """Golden case 29: fresher markers + '3+ years required' → conflict (the gate turns it into review)."""
    exp = parse("Freshers are encouraged to apply. 3+ years of experience required.", cfg)
    assert (exp.min_years, exp.requirement, exp.conflict) == (3, "required", True)


def test_no_conflict_below_hard_line_or_when_preferred(cfg: VeyraConfig) -> None:
    assert not parse("Freshers welcome. 1+ years of experience required.", cfg).conflict
    assert not parse("New grad role. 3+ years of experience preferred.", cfg).conflict


def test_none_text(cfg: VeyraConfig) -> None:
    exp = parse(None, cfg)
    assert (exp.min_years, exp.requirement, exp.fresher_signals, exp.evidence) == (
        None,
        "unspecified",
        (),
        None,
    )
