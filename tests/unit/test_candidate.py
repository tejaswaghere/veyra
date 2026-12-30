"""Synthetic evidence only. Never open the actual local profile in CI."""

from decimal import Decimal

import pytest
import yaml

from tests.unit.config.conftest import CONFIG_DIR
from veyra.candidate import ProfileError, load_candidate
from veyra.cli import main


@pytest.fixture
def profile():
    source = {"source": "interview", "review": "confirmed"}
    return {
        "version": 2,
        "as_of": "2026-10-01",
        "approved_for_generation": False,
        "sources": {"interview": "SENSITIVE"},
        "education": {
            **source,
            "university": "Example",
            "degree": "BSc",
            "branch": "CS",
            "start": "2024-09",
            "expected_graduation": "2028-07",
            "cgpa": 8.67,
            "scale": 10,
            "grade_source": "interview",
        },
        "availability": {**source, "internship_from": "2027-02"},
        "preferences": {
            **source,
            "primary": ["engineering"],
            "locations": ["India"],
            "indicative_inr_month": 5000,
        },
        "employment": {
            key: {
                **source,
                "title": "Intern",
                "employer": "Example",
                "kind": "internship",
                "start": start,
                "end": end,
            }
            for key, start, end in (("a", "2026-01", "2026-03"), ("b", "2026-03", "2026-06"))
        },
        "skills": {
            state: {**source, "state": state}
            for state in ("verified", "familiar", "learning", "desired", "absent", "unknown")
        },
        "projects": {
            "one": {
                **source,
                "name": "Example",
                "status": "completed",
                "contributions": {
                    "a": {**source, "text": "Wrote tests."},
                    "b": {"source": "interview", "text": "Unconfirmed."},
                },
            }
        },
    }


def save(tmp_path, data):
    path = tmp_path / "SENSITIVE.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_candidate_uses_explicit_evidence_only(tmp_path, profile, capsys):
    path = save(tmp_path, profile)
    original = path.read_bytes()
    c = load_candidate(path)
    assert c.education.cgpa == Decimal("8.67")
    assert c.confirmed_skills() == {"verified"}
    assert c.confirmed_contributions() == {("one", "a"): "Wrote tests."}
    assert c.professional_months is c.internship_months is None
    assert c.preferences.hard_minimum_inr_month is c.preferences.unpaid_allowed is None
    assert main(["validate-candidate", "--file", str(path)]) == 0
    assert "SENSITIVE" not in str(capsys.readouterr())
    assert path.read_bytes() == original


@pytest.mark.parametrize("status", ["planned", "ongoing", "unconfirmed"])
def test_plans_never_become_completed_claims(status, profile, tmp_path):
    profile["projects"]["one"]["status"] = status
    assert not load_candidate(save(tmp_path, profile)).confirmed_contributions()


@pytest.mark.parametrize(
    ("keys", "value"),
    [
        (("education", "scale"), 4),
        (("education", "start"), "2028-08"),
        (("education", "grade_source"), "missing"),
        (("employment", "a", "end"), "2025-03"),
        (("employment", "b", "start"), "2026-13"),
        (("availability", "internship_months"), 0),
        (("preferences", "hard_minimum_inr_month"), -1),
        (("professional_months",), 3),
        (("skills", "verified", "review"), "reported"),
        (("skills", "desired", "proficiency"), "advanced"),
        (("projects", "one", "contributions", "a", "source"), "missing"),
        (("approved_for_generation",), True),
        (("SENSITIVE",), "SENSITIVE"),
    ],
)
def test_invalid_profile_redacted(keys, value, profile, tmp_path, capsys):
    obj = profile
    for key in keys[:-1]:
        obj = obj[key]
    obj[keys[-1]] = value
    assert main(["validate-candidate", "--file", str(save(tmp_path, profile))]) == 2
    output = capsys.readouterr()
    assert not output.out and "invalid" in output.err and "SENSITIVE" not in output.err


@pytest.mark.parametrize(
    "text",
    ["[SENSITIVE", "name: SENSITIVE\nname: duplicate", "!!python/object:SENSITIVE {}", "!!float SENSITIVE"],
)
def test_yaml_failures_are_safe(text, tmp_path):
    path = tmp_path / "SENSITIVE"
    path.write_text(text)
    with pytest.raises(ProfileError) as exc:
        load_candidate(path)
    assert "SENSITIVE" not in str(exc.value)


def test_missing_candidate_has_no_side_effects(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["validate-candidate"]) == 2
    assert not (tmp_path / ".private").exists()
    assert "Cannot read" in capsys.readouterr().err


def test_public_validation_never_opens_private_data(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    private = tmp_path / ".private"
    private.mkdir()
    (private / "candidate.yaml").write_text("[SENSITIVE")
    monkeypatch.setattr("veyra.candidate.load_candidate", lambda *_: pytest.fail("read private data"))
    assert (
        main(
            [
                "--config-dir",
                str(CONFIG_DIR),
                "validate-config",
                "--data-dir",
                str(CONFIG_DIR.parent / "data"),
            ]
        )
        == 0
    )
    assert "SENSITIVE" not in str(capsys.readouterr())
