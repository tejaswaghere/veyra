"""Batch years, immediate joiners and skill matching (HANDOFF §13)."""

from __future__ import annotations

import pytest

from veyra.config import VeyraConfig
from veyra.normalize.batch import batch_years, immediate_joiner
from veyra.normalize.skills import match_skills


@pytest.mark.parametrize(
    ("text", "years"),
    [
        ("Open to 2025 and 2026 graduates only.", (2025, 2026)),  # golden case 23
        ("Eligible batches: 2024–2026.", (2024, 2025, 2026)),
        ("2024-26 batch pass-outs can apply.", (2024, 2025, 2026)),
        ("B.E./B.Tech 2025/2026 pass-outs", (2025, 2026)),
        ("Only 2027 batch students.", (2027,)),
        ("Candidates graduating in 2027 are eligible.", (2027,)),
        ("Year of passing: 2026", (2026,)),
        ("Class of 2027 only.", (2027,)),
        ("2024, 2025 and 2026 graduates may apply.", (2024, 2025, 2026)),
        # not batch years
        ("Founded in 2005, we have grown rapidly.", ()),
        ("Posted on 2026-09-20. Graduates welcome.", ()),  # the year is not next to the graduate wording
        ("Our 2026 roadmap includes GenAI.", ()),
        ("", ()),
    ],
)
def test_batch_years(text: str, years: tuple[int, ...]) -> None:
    assert batch_years(text) == years


def test_immediate_joiner(cfg: VeyraConfig) -> None:
    rules = cfg.rules.gates.batch
    assert immediate_joiner("Immediate joiners preferred.", rules)
    assert immediate_joiner("Should be able to join immediately.", rules)
    assert not immediate_joiner("Joining date: July 2027.", rules)
    assert not immediate_joiner(None, rules)


def test_skills_golden_case_1(cfg: VeyraConfig) -> None:
    m = match_skills("Python, ML, SQL, TensorFlow, Docker", cfg.profile.skills)
    assert m.core == ("python", "sql", "machine learning")  # config order; 'ML' via alias
    assert m.other == ("tensorflow", "docker")
    assert m.gap == ()


def test_skills_golden_case_3_gap(cfg: VeyraConfig) -> None:
    m = match_skills(
        "You will use Python, machine learning and SQL. PyTorch experience helps.", cfg.profile.skills
    )
    assert m.core == ("python", "sql", "machine learning")
    assert m.gap == ("pytorch",)


@pytest.mark.parametrize(
    ("text", "skill"),
    [
        ("Experience with sklearn pipelines", "scikit-learn"),
        ("scikit learn", "scikit-learn"),
        ("Scikit-Learn", "scikit-learn"),
        ("Build RESTful services", "rest api"),
        ("Design REST APIs", "rest api"),
        ("GenAI and LLM apps", "generative ai"),
        ("Gen AI projects", "generative ai"),
        ("Hands-on CV experience (OpenCV)", "computer vision"),
        ("Amazon Web Services", "aws"),
        ("machine-learning models", "machine learning"),
        ("Data analysis with pandas", "data analysis"),
        ("C++ and Go services", "c++"),
        ("Power BI dashboards", "power bi"),
    ],
)
def test_skill_aliases(text: str, skill: str, cfg: VeyraConfig) -> None:
    m = match_skills(text, cfg.profile.skills)
    assert skill in m.matched + m.gap


@pytest.mark.parametrize(
    ("text", "skill"),
    [
        ("Please upload your CV / resume", "computer vision"),  # alias lookahead excludes CV/resume
        ("Upload CV/Resume", "computer vision"),
        ("Experience with MySQL", "sql"),  # whole-word match only
        ("Javascript frontend", "java"),
        ("Gitlab administration", "git"),
        ("Excellent HTML skills", "ml"),
    ],
)
def test_skill_false_positives(text: str, skill: str, cfg: VeyraConfig) -> None:
    m = match_skills(text, cfg.profile.skills)
    assert skill not in m.matched + m.gap


def test_each_skill_counted_once(cfg: VeyraConfig) -> None:
    m = match_skills("Python python PYTHON; ML and machine learning", cfg.profile.skills)
    assert m.core == ("python", "machine learning")


def test_no_text(cfg: VeyraConfig) -> None:
    m = match_skills(None, cfg.profile.skills)
    assert (m.core, m.other, m.gap) == ((), (), ())
