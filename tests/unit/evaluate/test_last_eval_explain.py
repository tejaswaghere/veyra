"""A1: the persisted `last_eval` fields + `config_hash`; A3: `explain()` as the single explanation producer."""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.unit.config.conftest import CONFIG_DIR
from veyra.config import VeyraConfig, load_config
from veyra.evaluate.explain import (
    evaluation_fixtures,
    explain,
    explain_breakdown,
    load_fixture,
    render_full,
    render_line,
)
from veyra.evaluate.pipeline import Breakdown, process, to_last_eval
from veyra.models import DatePrecision, RawPosting, Salary, SalaryKind
from veyra.normalize.salary import salary_display

NOW = datetime(2026, 9, 24, 1, 47, tzinfo=UTC)
GOLDEN = Path(__file__).resolve().parents[2] / "fixtures" / "jobs"
LAST_EVAL_KEYS = {
    "decision", "band", "fit", "rank", "reasons", "flags",
    "fit_parts", "pref_parts", "role_tier", "role_match", "exp", "skills_matched", "skills_gap",
    "salary_display", "urgency_basis", "is_internship", "remote", "evaluated_at", "config_hash",
}  # fmt: skip


@pytest.fixture(scope="module")
def cfg() -> VeyraConfig:
    return load_config(CONFIG_DIR)


def golden(stem: str, cfg: VeyraConfig) -> Breakdown:
    fx = load_fixture(GOLDEN / f"{stem}.yaml")
    return process(fx.raw, cfg, now=fx.now, first_seen_at=fx.first_seen_at, baseline=fx.baseline)


def posting(**kw) -> RawPosting:
    base = dict(
        source="fixture", source_job_id="1", title="Machine Learning Engineer", company_name="Acme",
        company_id=None, locations_raw=("Pune",), url="https://example.com/j/1", apply_url=None,
        description_text="Freshers welcome. Python, SQL, machine learning, pandas, numpy.",
        description_is_partial=False, published_at=NOW - timedelta(hours=2),
        published_precision=DatePrecision.EXACT, posted_relative_text=None, salary_raw=None,
        employment_type=None, remote_hint=None, requisition_id=None, retrieved_at=NOW,
    )  # fmt: skip
    base.update(kw)
    return RawPosting(**base)


# ── A1: last_eval ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("path", evaluation_fixtures(GOLDEN), ids=lambda p: p.stem)
def test_last_eval_has_every_field_and_is_json_native(path: Path, cfg: VeyraConfig) -> None:
    fx = load_fixture(path)
    b = process(fx.raw, cfg, now=fx.now, first_seen_at=fx.first_seen_at, baseline=fx.baseline)
    le = to_last_eval(b, cfg, evaluated_at=fx.now)
    assert set(le) == LAST_EVAL_KEYS
    assert json.loads(json.dumps(le)) == le  # round-trips through JSONL unchanged
    ev = b.evaluation
    assert (le["decision"], le["band"], le["fit"], le["rank"]) == (ev.decision, ev.band, ev.fit, ev.rank)
    assert le["fit_parts"]["role"] + le["fit_parts"]["experience"] + le["fit_parts"]["skills"] == ev.fit
    assert le["rank"] == ev.fit + le["pref_parts"]["total"] + ev.urgency_adj
    assert set(le["exp"]) == {"min", "max", "requirement", "evidence"}
    assert le["config_hash"] == cfg.config_hash


def test_last_eval_content(cfg: VeyraConfig) -> None:
    le = to_last_eval(golden("03_bangalore_ml_1to3", cfg), cfg, evaluated_at=NOW)
    assert le["role_tier"] == "primary"
    assert le["exp"] == {
        "min": 1,
        "max": 3,
        "requirement": "required",
        "evidence": "We need 1–3 years of experience.",
    }
    assert le["skills_gap"] == ["pytorch"]
    assert le["evaluated_at"] == "2026-09-24T01:47:00+00:00"
    assert le["urgency_basis"] == "published"
    assert le["remote"] == "no"

    intern = to_last_eval(golden("14_aiml_intern_ppo_no_jd", cfg), cfg, evaluated_at=NOW)
    assert intern["is_internship"] is True
    assert intern["pref_parts"]["program"] == 2
    assert to_last_eval(golden("13_remote_india", cfg), cfg, evaluated_at=NOW)["remote"] == "india"


def test_salary_display_only_when_stated(cfg: VeyraConfig) -> None:
    assert to_last_eval(golden("19_salary_12_lpa", cfg), cfg, evaluated_at=NOW)["salary_display"] == "₹12 LPA"
    assert to_last_eval(golden("20_salary_undisclosed", cfg), cfg, evaluated_at=NOW)["salary_display"] is None
    assert (
        to_last_eval(golden("27_adzuna_predicted_salary", cfg), cfg, evaluated_at=NOW)["salary_display"]
        is None
    )


@pytest.mark.parametrize(
    ("salary", "internship", "expected"),
    [
        (Salary(SalaryKind.RANGE, 600_000, 800_000, "INR", "year", 600_000, 800_000, "x"), False, "₹6–8 LPA"),
        (Salary(SalaryKind.EXACT, 25_000, None, "INR", "month", 300_000, None, "x"), True, "Stipend ₹25k/mo"),
        (
            Salary(SalaryKind.RANGE, 90_000, 120_000, "USD", "year", None, None, "x"),
            False,
            "USD 90,000–120,000/year",
        ),
        (Salary(SalaryKind.ESTIMATED, 1e6, 1.4e6, "INR", "year", 1e6, 1.4e6, "x"), False, None),
        (Salary(SalaryKind.UNDISCLOSED, None, None, None, None, None, None, None), False, None),
    ],
)
def test_salary_display(salary: Salary, internship: bool, expected: str | None) -> None:
    assert salary_display(salary, internship=internship) == expected


def test_experience_evidence_is_clipped_to_160_chars(cfg: VeyraConfig) -> None:
    long_sentence = (
        "We need 0-2 years of experience " + "building reliable data pipelines " * 8 + "in Python."
    )
    b = process(posting(description_text=f"{long_sentence} SQL, machine learning."), cfg, now=NOW)
    evidence = to_last_eval(b, cfg, evaluated_at=NOW)["exp"]["evidence"]
    assert b.job.experience.evidence and len(b.job.experience.evidence) > 160
    assert len(evidence) == 160 and evidence.endswith("…")


def test_config_hash_is_stable_and_tracks_scoring_changes(cfg: VeyraConfig) -> None:
    assert load_config(CONFIG_DIR).config_hash == cfg.config_hash
    assert len(cfg.config_hash) == 12
    bands = cfg.rules.bands.model_copy(update={"good": 66})
    tuned = dataclasses.replace(cfg, rules=cfg.rules.model_copy(update={"bands": bands}))
    assert tuned.config_hash != cfg.config_hash


# ── A3: explain() ─────────────────────────────────────────────────────────────


def test_stored_record_explains_without_jd_or_breakdown(cfg: VeyraConfig) -> None:
    """A job read back from JSONL: only last_eval + record fields, no JD, no gate evidence."""
    b = golden("17_associate_engineer_no_jd", cfg)
    stored = json.loads(json.dumps(to_last_eval(b, cfg, evaluated_at=NOW)))
    e = explain(
        stored, title="Associate Engineer", company="FIS", locations=["Pune"],
        published_at=NOW - timedelta(hours=4), first_seen_at=NOW - timedelta(hours=3), now=NOW + timedelta(days=2),
    )  # fmt: skip
    text = render_full(e)
    assert "decision  REVIEW · band REVIEW · fit 57" in text
    assert "? AMBIGUOUS_ROLE" in text
    assert "experience   20  entry_level_title_unstated" in text
    assert "(title only: no JD)" in text
    assert "posted 2d ago · first seen 2d ago" in text
    assert f"config {cfg.config_hash}" in text


def test_breakdown_and_stored_paths_agree(cfg: VeyraConfig) -> None:
    b = golden("03_bangalore_ml_1to3", cfg)
    fresh = explain_breakdown(b, cfg, now=NOW)
    stored = explain(
        json.loads(json.dumps(to_last_eval(b, cfg, evaluated_at=NOW))),
        title=b.job.raw.title, company=b.job.company_display, locations=b.job.raw.locations_raw,
        published_at=b.urgency.best_date, first_seen_at=None, now=NOW,
    )  # fmt: skip
    assert render_full(stored) == render_full(fresh)  # no reasons fired, so gate evidence doesn't differ
    assert "“We need 1–3 years of experience.”" in render_full(fresh)


@pytest.mark.parametrize(
    ("stem", "line"),
    [
        ("03_bangalore_ml_1to3", "✓ Python, SQL, Machine learning   △ PyTorch"),
        ("14_aiml_intern_ppo_no_jd", "✓ Machine learning   (no JD details)"),
        ("26_senior_slash_software_engineer", None),
    ],
)
def test_digest_line(stem: str, line: str | None, cfg: VeyraConfig) -> None:
    got = render_line(explain_breakdown(golden(stem, cfg), cfg, now=NOW))
    if line is None:
        assert "⚠ multi-level title" in got
    else:
        assert got == line


def test_warnings_include_immediate_joiner_penalty(cfg: VeyraConfig) -> None:
    b = process(
        posting(description_text="Python, SQL, machine learning. Immediate joiners only."), cfg, now=NOW
    )
    e = explain_breakdown(b, cfg, now=NOW)
    assert "⚠ immediate joiner" in render_line(e)
    assert "immediate joiner (-5)" in render_full(e)


def test_unknown_urgency_basis_says_so(cfg: VeyraConfig) -> None:
    fx = load_fixture(GOLDEN / "11_missing_publication_date.yaml")
    b = process(fx.raw, cfg, now=fx.now, first_seen_at=fx.first_seen_at, baseline=True)
    assert "Freshness  age unknown (unknown)" in render_full(explain_breakdown(b, cfg, now=fx.now))
