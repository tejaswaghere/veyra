"""HANDOFF §13 invariants, looped over every golden case × mutations.

- Changing salary never changes `decision` or `band`.
- Company boost 0↔3 never changes `band`.
- cap_min ≤ preference ≤ cap_max.
- With `ordering: band_then_rank`, no GOOD job is ever ordered above a STRONG job.
"""

from __future__ import annotations

import dataclasses
import random
from itertools import pairwise
from pathlib import Path

import pytest

from tests.unit.config.conftest import CONFIG_DIR
from veyra.config import VeyraConfig, load_config
from veyra.evaluate.explain import Fixture, evaluation_fixtures, load_fixture
from veyra.evaluate.pipeline import BAND_ORDER, Breakdown, order, process
from veyra.models import Band, RawPosting, SalaryRaw

FIXTURES = evaluation_fixtures(Path(__file__).resolve().parents[1] / "fixtures" / "jobs")

SALARY_MUTATIONS: dict[str, SalaryRaw | None] = {
    "none": None,
    "below_min_4lpa": SalaryRaw(400_000, None, "INR", "year", False, "mutation"),
    "at_min_6lpa": SalaryRaw(600_000, 600_000, "INR", "year", False, "mutation"),
    "strong_12_16lpa": SalaryRaw(1_200_000, 1_600_000, "INR", "year", False, "mutation"),
    "huge_1cr": SalaryRaw(10_000_000, None, "INR", "year", False, "mutation"),
    "monthly_stipend": SalaryRaw(30_000, None, "INR", "month", False, "mutation"),
    "estimated": SalaryRaw(2_000_000, 3_000_000, "INR", "year", True, "mutation"),
    "usd": SalaryRaw(150_000, 200_000, "USD", "year", False, "mutation"),
}


@pytest.fixture(scope="module")
def cfg() -> VeyraConfig:
    return load_config(CONFIG_DIR)


@pytest.fixture(scope="module")
def fixtures() -> list[Fixture]:
    return [load_fixture(p) for p in FIXTURES]


def run(fx: Fixture, cfg: VeyraConfig, raw: RawPosting | None = None) -> Breakdown:
    return process(raw or fx.raw, cfg, now=fx.now, first_seen_at=fx.first_seen_at, baseline=fx.baseline)


def with_boost(cfg: VeyraConfig, boost: int) -> VeyraConfig:
    companies = [c.model_copy(update={"boost": boost}) for c in cfg.sources.companies]
    return dataclasses.replace(cfg, sources=cfg.sources.model_copy(update={"companies": companies}))


def with_caps(cfg: VeyraConfig, cap_min: int, cap_max: int) -> VeyraConfig:
    pref = cfg.rules.preference.model_copy(update={"cap_min": cap_min, "cap_max": cap_max})
    return dataclasses.replace(cfg, rules=cfg.rules.model_copy(update={"preference": pref}))


@pytest.mark.parametrize("mutation", SALARY_MUTATIONS, ids=list(SALARY_MUTATIONS))
def test_salary_never_changes_decision_or_band(
    mutation: str, cfg: VeyraConfig, fixtures: list[Fixture]
) -> None:
    salary = SALARY_MUTATIONS[mutation]
    for fx in fixtures:
        base = run(fx, cfg).evaluation
        # A structured salary_raw takes precedence over salary text in the JD, so this replaces it outright.
        mutated = run(fx, cfg, dataclasses.replace(fx.raw, salary_raw=salary)).evaluation
        assert (mutated.decision, mutated.band) == (base.decision, base.band), f"{fx.path.stem} × {mutation}"
        assert mutated.fit == base.fit, f"{fx.path.stem} × {mutation}"


@pytest.mark.parametrize("internship", [False, True])
def test_salary_invariant_holds_for_internships_too(internship: bool, cfg: VeyraConfig, fixtures) -> None:
    for fx in fixtures:
        raw = dataclasses.replace(fx.raw, employment_type="intern" if internship else "full_time")
        base = run(fx, cfg, raw).evaluation
        for salary in SALARY_MUTATIONS.values():
            ev = run(fx, cfg, dataclasses.replace(raw, salary_raw=salary)).evaluation
            assert (ev.decision, ev.band) == (base.decision, base.band), fx.path.stem


def test_company_boost_never_changes_band(cfg: VeyraConfig, fixtures: list[Fixture]) -> None:
    lo, hi = with_boost(cfg, 0), with_boost(cfg, 3)
    boosted_any = False
    for fx in fixtures:
        a, b = run(fx, lo).evaluation, run(fx, hi).evaluation
        assert (a.decision, a.band, a.fit) == (b.decision, b.band, b.fit), fx.path.stem
        boosted_any |= b.pref_company == 3
    assert boosted_any  # the mutation really reached some jobs (fixtures with a known company)


@pytest.mark.parametrize(("cap_min", "cap_max"), [(-10, 15), (-2, 2), (-20, 20), (-1, 1)])
def test_preference_within_caps(
    cap_min: int, cap_max: int, cfg: VeyraConfig, fixtures: list[Fixture]
) -> None:
    capped = with_boost(with_caps(cfg, cap_min, cap_max), 3)
    for fx in fixtures:
        for salary in SALARY_MUTATIONS.values():
            for joiner_text in ("", "\nImmediate joiners only."):
                raw = dataclasses.replace(
                    fx.raw,
                    salary_raw=salary,
                    description_text=(fx.raw.description_text or "") + joiner_text or None,
                )
                ev = run(fx, capped, raw).evaluation
                assert cap_min <= ev.preference <= cap_max, fx.path.stem
                assert ev.rank == ev.fit + ev.preference + ev.urgency_adj


def test_band_then_rank_never_puts_good_above_strong(cfg: VeyraConfig, fixtures: list[Fixture]) -> None:
    assert cfg.rules.ordering == "band_then_rank"
    # Boost every company so GOOD jobs get high ranks too; shuffle input order.
    boosted = with_boost(cfg, 3)
    items = [run(fx, boosted, dataclasses.replace(fx.raw, salary_raw=s)) for fx in fixtures
             for s in SALARY_MUTATIONS.values()]  # fmt: skip
    bands_present = {b.evaluation.band for b in items}
    assert {Band.STRONG, Band.GOOD} <= bands_present
    rng = random.Random(7)
    for _ in range(20):
        rng.shuffle(items)
        ordered = order(items, boosted)
        seen = [BAND_ORDER[b.evaluation.band] for b in ordered]
        assert seen == sorted(seen)
        # and within a band, rank never increases
        for x, y in pairwise(ordered):
            if x.evaluation.band == y.evaluation.band:
                assert x.evaluation.rank >= y.evaluation.rank


def test_rank_ordering_is_rank_only(cfg: VeyraConfig, fixtures: list[Fixture]) -> None:
    rank_cfg = dataclasses.replace(cfg, rules=cfg.rules.model_copy(update={"ordering": "rank"}))
    ordered = order([run(fx, rank_cfg) for fx in fixtures], rank_cfg)
    ranks = [b.evaluation.rank for b in ordered]
    assert ranks == sorted(ranks, reverse=True)
