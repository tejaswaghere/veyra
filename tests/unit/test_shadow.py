"""Private comparison contracts, with synthetic applicants and job requirements."""

import pytest

from tests.unit.test_candidate import profile as profile_fixture
from tests.unit.test_candidate import save
from veyra.candidate import load_candidate
from veyra.config import load_config
from veyra.evaluate.explain import FIXTURE_NOW as NOW
from veyra.evaluate.explain import posting_from_dict
from veyra.evaluate.requirements import qualifications
from veyra.evaluate.shadow import assess
from veyra.normalize.posting import normalize_posting

profile = profile_fixture


@pytest.fixture(scope="module")
def cfg():
    return load_config("config")


@pytest.fixture
def evaluate(profile, cfg, tmp_path):
    profile["availability"]["full_time_from"] = "2027-07"
    profile["skills"]["Python"] = {"state": "verified", "review": "confirmed", "source": "interview"}
    profile["skills"]["Rust"] = {"state": "absent", "review": "confirmed", "source": "interview"}

    def run(text, title="AI Engineer", *, discovery=False, **kwargs):
        raw = posting_from_dict(
            dict(title=title, description=text, locations=["Pune"], **kwargs), stem="test", now=NOW
        )
        return assess(
            normalize_posting(raw, cfg),
            load_candidate(save(tmp_path, profile)),
            cfg,
            now=NOW,
            discovery=discovery,
        )

    return run


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("4 years of professional experience required. 1 year of Python required.", "professional"),
        ("4 years work experience and 1 year Python experience.", "professional"),
        ("36 months of experience. Python SQL machine learning", "professional"),
        ("3-4 YOE. Python SQL", "professional"),
        ("Three years of non-internship professional experience.", "professional"),
        ("Two years of professional experience.", "professional"),
        ("Freshers welcome. Must have 3+ years of experience.", "professional"),
        ("Immediate joiners only. Python SQL machine learning", "immediate"),
        ("Must start October 2026.", "start"),
        ("Apply by 1 September 2026. Python SQL machine learning", "expired"),
        ("Applications closed.", "closed"),
        ("Master’s degree or MBA required. Python", "postgraduate"),
        ("Graduation by June 2028", "graduation_deadline"),
        ("Minimum CGPA of 8.68/10", "grade"),
        ("Must know Rust and Python", "missing_skill"),
    ],
)
def test_blockers(evaluate, text, code):
    result = evaluate(text)
    assert result.lane == "exclude"
    assert any(f.code == code and f.evidence in text for f in result.blockers)


@pytest.mark.parametrize(
    "text",
    [
        "Complementary health screening for 35 yrs. and above",
        "Our product launched 3 years ago.",
        "5 years of innovation.",
        "4-year degree required.",
        "3-year service agreement required.",
        "Training lasts 36 months.",
        "6-month internship building Python APIs.",
        "2 years of training are included.",
        "Age 18-35 years.",
        "We were founded 25 years ago.",
        "Must master the basics of software development.",
    ],
)
def test_non_requirements(text):
    assert not qualifications(text)


@pytest.mark.parametrize(
    ("text", "months"),
    [
        ("0-1 years experience", 0),
        ("0 to 2 years", 0),
        ("3+ years", 36),
        ("3–4 YOE", 36),
        ("18 months of experience", 18),
        ("1.5 years of experience", 18),
    ],
)
def test_units(text, months):
    assert qualifications(text)[0].minimum == months


def test_alternative_education_paths(evaluate):
    assert evaluate("Bachelor's with 4 years experience or master's with 0 years experience.").blockers
    assert not evaluate("Bachelor's with 0 years experience or master's with 4 years experience.").blockers
    assert not evaluate("Bachelor's or master's degree required.").blockers
    assert not evaluate("3 years of experience or extensive internship experience.").blockers
    assert evaluate("4 years experience with Python or Java.").blockers


def test_experience_preferences_do_not_earn_fresher_credit(evaluate):
    a = evaluate("Previous internship experience mandatory. Python SQL")
    assert not a.positives and a.lane == "discovery"
    b = evaluate("Preferred qualifications\n3 years of experience\nRequirements\nPython mandatory")
    assert b.requirements[0].preferred and not b.blockers
    assert not evaluate("Up to 3 years of experience.").blockers


def test_title_only_and_partial(evaluate):
    assert evaluate(None).status == "insufficient_information"
    assert evaluate(None, "AI/ML Intern - 2026 batch only").lane == "exclude"
    assert evaluate(None, "AI Video Creator Intern").lane == "exclude"
    assert evaluate("Python required", "AI Intern", description_is_partial=True).lane == "check"
    assert evaluate("Must start October 2026", "AI Intern").lane == "exclude"


def test_skill_sections_and_alternatives(evaluate):
    result = evaluate(
        "About us\nOur company uses AWS and PyTorch.\nRequirements\nPython\nPreferred skills\nSQL"
    )
    assert result.required == ("python",) and result.optional == ("sql",)
    assert result.confirmed == ("python",)
    assert not evaluate("Must know Python or Rust").blockers
    assert not evaluate("Rust preferred").blockers


def test_academic_unknowns_and_duration(evaluate, profile):
    profile["education"]["scale"] = None
    a = evaluate(
        "CGPA of 9.0. Tier 1 college. 9-month full-time internship. Must be enrolled. No active backlogs. Return to college. NOC required.",
        "ML Intern",
    )
    assert {x.code for x in a.checks} >= {
        "grade_scale",
        "college",
        "duration",
        "enrolment",
        "backlogs",
        "return_to_study",
        "university_permission",
    }
    assert a.lane == "check"


def test_compatible_role_and_location(evaluate):
    jd = "Freshers welcome. Build software, write automated tests, and implement new services for our platform. Python required."
    assert evaluate(jd).lane == "apply"
    assert evaluate(jd, extra={"end_date": "2026-08-01"}).lane == "exclude"


@pytest.mark.parametrize(
    "text",
    [
        "Show coursework, research, hackathons, or prior internships building LLMs.",
        "Prior internship experience or coursework in finance.",
    ],
)
def test_alternate_evidence_requires_review(evaluate, text):
    result = evaluate(text)
    assert "project_path" in {r.code for r in result.checks}
    assert "prior_internship" not in {r.kind for r in result.requirements}


def test_internship_specialization_is_not_automatic(evaluate):
    assert "prior_internship" in {r.code for r in evaluate("Prior internship in finance required.").checks}
    assert not qualifications("Non-internship experience required.")


def test_private_graduation_overrides_public_batch(evaluate):
    assert evaluate(None, "AI Intern - 2027 batch only").lane == "exclude"
    assert evaluate(None, "AI Intern - 2028 batch only").lane == "check"


def test_course_and_college(evaluate):
    a = evaluate("B Tech in computer science from a reputed college.")
    assert not a.blockers
    assert {"college", "undergraduate"} <= {f.code for f in a.checks}
    assert "college" not in {f.code for f in evaluate("We have a Tier-1 global fund.").checks}


def test_no_inherited_experience(evaluate):
    assert not qualifications("One joined the team and has been working in engineering for 9 years.")
    assert not qualifications("Freshers who joined 3 months back are working in engineering.")
    a = evaluate("About us\nWhat you'll bring to the role\n6 - 10 years of experience in support.")
    assert a.lane == "exclude"
    assert evaluate(
        "Who we are\nWe'd love to hear from you, if you have:\nExperience: 4 to 8 years."
    ).blockers


def test_good_to_have_is_optional(evaluate):
    a = evaluate("Requirements\nPython\nGood to Have\nRust")
    assert a.optional == ("rust",) and not a.blockers


def test_soft_pay_floor_and_onsite(evaluate):
    low = evaluate(
        "Stipend INR 4,000 per month. Full-time internship onsite. Build Python APIs and test AI models in production.",
        "ML Intern",
    )
    assert {"stipend", "onsite", "full_time_internship"} <= {f.code for f in low.checks}
    assert not low.blockers
    enough = evaluate("Stipend INR 6,000 per month. Build Python APIs.", "ML Intern")
    assert "stipend" not in {f.code for f in enough.checks}


def test_discovery_differentiators(evaluate):
    text = "Must-have:\nWorking knowledge of LLMs and probability.\nStrong differentiators\nRust\nMindset\nBuild software."
    result = evaluate(text, "ML Intern", discovery=True)
    assert result.required == ("llm", "probability")
    assert result.optional == ("rust",) and not result.blockers
    assert evaluate(text, "ML Intern").blockers


def test_discovery_experience_not_lost_after_company_overview(evaluate):
    r = evaluate(
        "Company Overview\nWe are a software company.\nWe are looking for an engineer with 0.6 to 2 years of experience.",
        discovery=True,
    )
    assert r.requirements[0].minimum == 8 and "professional" in {f.code for f in r.checks}
    r = evaluate("Qualifications\n2 or more years in engineering", discovery=True)
    assert r.blockers[0].code == "professional"
    assert r.blockers[0].evidence == "2 or more years in engineering"
    assert not evaluate("6 or more months of training", discovery=True).blockers


def test_discovery_program_year_not_inferred_as_qualification(evaluate):
    r = evaluate(
        "Build data features for Tier 1 banks.",
        "Software Developer, 2027 Leadership Development Program",
        discovery=True,
    )
    assert r.lane == "discovery" and not r.blockers
    assert "college" not in {f.code for f in r.checks}


def test_fields_of_study_are_not_skill_requirements(evaluate):
    result = evaluate(
        "Must-have\nCurrently pursuing a Bachelor's or Master's in Computer Science, Machine Learning, NLP or related field.\nStrong Python and statistics.\nStrong differentiators\nExposure to multilingual NLP.",
        "AI Intern",
        discovery=True,
    )
    assert result.required == ("python", "statistics")
    assert "nlp" in result.optional and not result.blockers
    result = evaluate(
        "Requirements\nBachelor's degree in Computer Science with proficiency in Rust.", discovery=True
    )
    assert "rust" in result.required
