"""Gate/preference/urgency rules the golden cases don't reach, plus `veyra explain` CLI behaviour."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.unit.config.conftest import CONFIG_DIR
from veyra.cli import main
from veyra.config import VeyraConfig, load_config
from veyra.evaluate.pipeline import band_for, process
from veyra.models import Band, DatePrecision, Decision, RawPosting, SalaryRaw

NOW = datetime(2026, 9, 24, 1, 47, tzinfo=UTC)
GOLDEN = Path(__file__).resolve().parents[2] / "fixtures" / "jobs"
GOOD_JD = "Freshers welcome. Python, SQL, machine learning, pandas, numpy."


@pytest.fixture(scope="module")
def cfg() -> VeyraConfig:
    return load_config(CONFIG_DIR)


def posting(**kw) -> RawPosting:
    base = dict(
        source="fixture", source_job_id="1", title="Machine Learning Engineer", company_name="Acme",
        company_id=None, locations_raw=("Pune",), url="https://example.com/j/1", apply_url=None,
        description_text=GOOD_JD, description_is_partial=False, published_at=NOW - timedelta(hours=2),
        published_precision=DatePrecision.EXACT, posted_relative_text=None, salary_raw=None,
        employment_type=None, remote_hint=None, requisition_id=None, retrieved_at=NOW,
    )  # fmt: skip
    base.update(kw)
    return RawPosting(**base)


def ev(raw: RawPosting, cfg: VeyraConfig, **kw):
    return process(raw, cfg, now=NOW, **kw).evaluation


def test_outside_india_rejects_indiana_but_not_unknown_or_remote(cfg: VeyraConfig) -> None:
    assert "OUTSIDE_INDIA" in ev(posting(locations_raw=("Indianapolis, IN",)), cfg).reasons
    assert "OUTSIDE_INDIA" in ev(posting(locations_raw=("London, United Kingdom", "Austin, TX")), cfg).reasons
    assert "OUTSIDE_INDIA" not in ev(posting(locations_raw=("Austin, TX", "Pune")), cfg).reasons
    assert "OUTSIDE_INDIA" not in ev(posting(locations_raw=("Sydney",)), cfg).reasons  # unknown ≠ foreign
    remote = ev(posting(locations_raw=("Remote",)), cfg)
    assert remote.decision == Decision.ACCEPT
    assert "remote_unclear" in remote.flags
    assert remote.pref_location == 1  # remote_unscoped_tier 4


def test_outside_india_can_be_switched_off(cfg: VeyraConfig) -> None:
    locs = cfg.profile.locations.model_copy(update={"reject_outside_india": False})
    relaxed = dataclasses.replace(cfg, profile=cfg.profile.model_copy(update={"locations": locs}))
    assert "OUTSIDE_INDIA" not in ev(posting(locations_raw=("Singapore",)), relaxed).reasons


def test_technical_override_saves_non_technical_words(cfg: VeyraConfig) -> None:
    assert "NON_TECHNICAL" in ev(posting(title="Sales Executive"), cfg).reasons
    assert "NON_TECHNICAL" not in ev(posting(title="Marketing Data Engineer"), cfg).reasons
    assert "NON_TECHNICAL" not in ev(posting(title="Salesforce Developer"), cfg).reasons  # whole word 'sales'


def test_all_fired_reasons_are_recorded(cfg: VeyraConfig) -> None:
    e = ev(posting(title="Senior Sales Manager", locations_raw=("Austin, TX",)), cfg)
    assert e.decision == Decision.REJECT
    assert e.reasons[:3] == ("OUTSIDE_INDIA", "NON_TECHNICAL", "OFF_TARGET_ROLE")  # §7 order
    assert "SENIORITY" in e.reasons


def test_internship_stipend_is_displayed_not_scored(cfg: VeyraConfig) -> None:
    stipend = SalaryRaw(50_000, None, "INR", "month", False, "jd")  # ₹6 LPA annualised
    intern = ev(posting(title="ML Intern", salary_raw=stipend), cfg)
    assert intern.pref_salary == 0
    full_time = ev(posting(salary_raw=stipend), cfg)
    assert full_time.pref_salary == 2  # ₹6 LPA ≥ minimum


def test_salary_scoring_can_be_disabled(cfg: VeyraConfig) -> None:
    sal = cfg.profile.salary.model_copy(update={"enabled": False})
    off = dataclasses.replace(cfg, profile=cfg.profile.model_copy(update={"salary": sal}))
    assert ev(posting(salary_raw=SalaryRaw(2_000_000, None, "INR", "year", False, "x")), off).pref_salary == 0


def test_immediate_joiner_penalty_not_for_internships(cfg: VeyraConfig) -> None:
    jd = GOOD_JD + " Immediate joiners preferred."
    assert ev(posting(description_text=jd), cfg).pref_availability == -5
    assert ev(posting(title="ML Intern", description_text=jd), cfg).pref_availability == 0


def test_ppo_bonus_only_for_internships(cfg: VeyraConfig) -> None:
    assert ev(posting(title="ML Intern (PPO)"), cfg).pref_program == 2
    assert ev(posting(description_text=GOOD_JD + " PPO for interns."), cfg).pref_program == 0


def test_company_boost_from_config(cfg: VeyraConfig) -> None:
    assert ev(posting(company_name="Citicorp Services India Pvt Ltd"), cfg).pref_company == 2
    assert ev(posting(company_id="redhat"), cfg).pref_company == 1
    assert ev(posting(), cfg).pref_company == 0


@pytest.mark.parametrize(
    ("hours", "tier", "adj"),
    [
        (1, "high", 3),
        (24, "high", 3),
        (25, "medium", 1),
        (72, "medium", 1),
        (100, "low", 0),
        (169, "stale", -8),
    ],
)
def test_urgency_tiers(hours: int, tier: str, adj: int, cfg: VeyraConfig) -> None:
    e = ev(posting(published_at=NOW - timedelta(hours=hours)), cfg)
    assert (e.urgency.value, e.urgency_adj) == (tier, adj)


def test_email_source_urgency_basis(cfg: VeyraConfig) -> None:
    e = ev(posting(source="email:linkedin", published_precision=DatePrecision.DAY), cfg)
    assert e.urgency_basis == "email"


def test_deadline_soon_flag(cfg: VeyraConfig) -> None:
    soon = ev(posting(description_text=GOOD_JD + " Apply by 26 Sep 2026."), cfg)
    later = ev(posting(description_text=GOOD_JD + " Apply by 30 Oct 2026."), cfg)
    assert "deadline_soon" in soon.flags
    assert "deadline_soon" not in later.flags


@pytest.mark.parametrize(
    ("fit", "decision", "band"),
    [
        (80, Decision.ACCEPT, Band.STRONG),
        (79, Decision.ACCEPT, Band.GOOD),
        (65, Decision.ACCEPT, Band.GOOD),
        (64, Decision.ACCEPT, Band.REVIEW),
        (55, Decision.ACCEPT, Band.REVIEW),
        (54, Decision.ACCEPT, Band.BELOW),
        (95, Decision.REVIEW, Band.REVIEW),  # review decision caps the band
        (54, Decision.REVIEW, Band.BELOW),
        (100, Decision.REJECT, Band.BELOW),
    ],
)
def test_band_for(fit: int, decision: Decision, band: Band, cfg: VeyraConfig) -> None:
    assert band_for(fit, decision, cfg) == band


def test_unverified_experience_caps_band_at_good(cfg: VeyraConfig) -> None:
    assert band_for(95, Decision.ACCEPT, cfg, experience_unverified=True) == Band.GOOD
    assert band_for(70, Decision.ACCEPT, cfg, experience_unverified=True) == Band.GOOD
    assert band_for(60, Decision.ACCEPT, cfg, experience_unverified=True) == Band.REVIEW


def test_snippet_without_experience_wording_is_unverified(cfg: VeyraConfig) -> None:
    jd = "Python, SQL, machine learning, pandas, numpy, scikit-learn, tensorflow, docker."
    snippet = ev(posting(description_text=jd, description_is_partial=True), cfg)
    assert "experience_unverified" in snippet.flags
    assert snippet.band == Band.GOOD
    full = ev(posting(description_text=jd), cfg)  # a full JD that never asks for years: trusted
    assert "experience_unverified" not in full.flags
    fresher = ev(posting(description_is_partial=True), cfg)  # GOOD_JD says "Freshers welcome"
    assert "experience_unverified" not in fresher.flags


@pytest.mark.parametrize(
    ("jd", "decision", "reason"),
    [
        ("2+ years of experience required. Python, SQL.", Decision.REJECT, "EXPERIENCE_REQUIRED"),
        ("Requirements: 3-5 years in NLP. Python, SQL.", Decision.REJECT, "EXPERIENCE_REQUIRED"),
        ("5+ years of experience is a plus. Python, SQL.", Decision.REVIEW, "EXPERIENCE_PREFERRED"),
        ("1+ years of experience with Python, SQL.", Decision.ACCEPT, None),  # stretch, still shown
        ("2+ years of experience preferred. Python, SQL.", Decision.ACCEPT, None),
    ],
)
def test_experience_gate_for_fresher_target(jd: str, decision: Decision, reason, cfg: VeyraConfig) -> None:
    e = ev(posting(description_text=jd), cfg)
    assert e.decision == decision
    if reason:
        assert reason in e.reasons


@pytest.mark.parametrize(
    ("title", "jd", "decision", "reason"),
    [
        # programme titles that name no role: ambiguous, so the JD's core skills decide accept vs review
        (
            "Apprentice Hiring for 2026- 2027",
            "Python, SQL and machine learning projects.",
            Decision.ACCEPT,
            None,
        ),
        ("Citi India Apprenticeship Program", "Work across teams.", Decision.REVIEW, "AMBIGUOUS_ROLE"),
        ("Graduate Trainee", None, Decision.REVIEW, "AMBIGUOUS_ROLE"),
        # programmes outside tech are still rejected
        ("HR Apprentice", None, Decision.REJECT, "NON_TECHNICAL"),
        ("Apprentice Role for Non-Technology hiring, NCT", None, Decision.REJECT, "NON_TECHNICAL"),
        ("Citi India Apprenticeship Program - SS Ops", None, Decision.REJECT, "NON_TECHNICAL"),
        ("CFO Intern", None, Decision.REJECT, "NON_TECHNICAL"),
        ("Machine Learning Operations Engineer", None, Decision.ACCEPT, None),  # 'engineer' overrides
        ("Account Executive", None, Decision.REJECT, "NON_TECHNICAL"),
    ],
)
def test_programme_titles(title: str, jd, decision: Decision, reason, cfg: VeyraConfig) -> None:
    e = ev(posting(title=title, description_text=jd), cfg)
    assert e.decision == decision, e.reasons
    if reason:
        assert reason in e.reasons


def test_cli_explain_fixture(capsys) -> None:
    code = main(
        ["--config-dir", str(CONFIG_DIR), "explain", str(GOLDEN / "17_associate_engineer_no_jd.yaml")]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "decision  REVIEW · band REVIEW · fit 57" in out
    assert "? AMBIGUOUS_ROLE: 'associate engineer' with 0/2 core skills" in out
    assert "experience   20  entry_level_title_unstated" in out


def test_cli_explain_unknown_id(capsys, tmp_path: Path) -> None:
    argv = ["--config-dir", str(CONFIG_DIR), "explain", "vy_3f9a2c01d4", "--state-dir", str(tmp_path)]
    assert main(argv) == 2
    assert "no job 'vy_3f9a2c01d4'" in capsys.readouterr().err
