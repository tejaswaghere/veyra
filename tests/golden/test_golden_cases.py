"""HANDOFF §13 golden cases 1–8, 11–31. The dedupe cases 9–10 are in test_dedupe_cases.py."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.unit.config.conftest import CONFIG_DIR
from veyra.config import VeyraConfig, load_config
from veyra.evaluate.explain import (
    FIXTURE_NOW,
    Fixture,
    evaluation_fixtures,
    explain_breakdown,
    load_fixture,
    render_full,
)
from veyra.evaluate.pipeline import Breakdown, process

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "jobs"
ALL_PATHS = sorted(FIXTURES.glob("*.yaml"))
PATHS = evaluation_fixtures(FIXTURES)
EXPECTED_CASES = {*range(1, 32)}


@pytest.fixture(scope="module")
def cfg() -> VeyraConfig:
    return load_config(CONFIG_DIR)


def run(fx: Fixture, cfg: VeyraConfig) -> Breakdown:
    return process(fx.raw, cfg, now=fx.now, first_seen_at=fx.first_seen_at, baseline=fx.baseline)


def test_every_golden_case_has_a_fixture() -> None:
    assert {int(p.stem.split("_")[0]) for p in ALL_PATHS} == EXPECTED_CASES
    assert {int(p.stem.split("_")[0]) for p in PATHS} == EXPECTED_CASES - {9, 10}


@pytest.mark.parametrize("path", PATHS, ids=[p.stem for p in PATHS])
def test_golden_case(path: Path, cfg: VeyraConfig) -> None:
    fx = load_fixture(path)
    b = run(fx, cfg)
    ev, job, exp = b.evaluation, b.job, fx.expected
    context = f"\n{render_full(explain_breakdown(b, cfg, now=fx.now))}"

    assert ev.decision.value == exp["decision"], context
    if "band" in exp:
        assert ev.band.value == exp["band"], context
    if "fit" in exp:
        assert ev.fit == exp["fit"], context
    for code in exp.get("reasons", []):
        assert code in ev.reasons, context
    for code in exp.get("not_reasons", []):
        assert code not in ev.reasons, context
    for flag in exp.get("flags", []):
        assert flag in ev.flags, context
    for flag in exp.get("not_flags", []):
        assert flag not in ev.flags, context
    for field, value in exp.get("fields", {}).items():
        got = getattr(ev, field)
        assert (got.value if hasattr(got, "value") else got) == value, f"{field}{context}"
    for field, value in exp.get("job", {}).items():
        got = job.salary.kind.value if field == "salary_kind" else getattr(job, field)
        assert (list(got) if isinstance(got, tuple) else got) == value, f"{field}{context}"


def test_salary_twins_share_a_band(cfg: VeyraConfig) -> None:
    """Cases 18–20: ₹4 LPA / ₹12 LPA / undisclosed twins differ only in preference, never in band."""
    twins = [run(load_fixture(FIXTURES / f"{stem}.yaml"), cfg) for stem in
             ("18_salary_4_lpa", "19_salary_12_lpa", "20_salary_undisclosed")]  # fmt: skip
    assert len({b.evaluation.band for b in twins}) == 1
    assert len({b.evaluation.fit for b in twins}) == 1
    assert [b.evaluation.pref_salary for b in twins] == [0, 4, 0]


def test_estimated_salary_is_never_shown(cfg: VeyraConfig) -> None:
    """Case 27: the explain output must not leak the predicted amount."""
    b = run(load_fixture(FIXTURES / "27_adzuna_predicted_salary.yaml"), cfg)
    text = render_full(explain_breakdown(b, cfg, now=FIXTURE_NOW))
    assert "1,000,000" not in text and "1,400,000" not in text
    assert "estimated by source" in text


def test_greenhouse_updated_at_is_never_the_posting_date(cfg: VeyraConfig) -> None:
    """Case 25: an old `updated_at` in extra must not make the job look stale."""
    fx = load_fixture(FIXTURES / "25_greenhouse_updated_at_only.yaml")
    b = run(fx, cfg)
    assert b.urgency.best_date == fx.first_seen_at


def test_baseline_run_has_unknown_urgency_without_published_date(cfg: VeyraConfig) -> None:
    fx = load_fixture(FIXTURES / "11_missing_publication_date.yaml")
    b = process(fx.raw, cfg, now=fx.now, first_seen_at=fx.first_seen_at, baseline=True)
    assert (b.evaluation.urgency.value, b.evaluation.urgency_basis, b.evaluation.urgency_adj) == (
        "unknown",
        "unknown",
        0,
    )
