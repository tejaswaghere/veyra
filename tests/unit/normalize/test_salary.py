"""Salary strings and annualisation (HANDOFF §9, §13 'salary strings')."""

from __future__ import annotations

import pytest

from veyra.models import SalaryKind, SalaryRaw
from veyra.normalize.salary import is_stipend, normalize_salary, parse_salary_text


@pytest.mark.parametrize(
    ("text", "lo", "hi", "period"),
    [
        # §9 examples
        ("₹6–8 LPA", 600_000, 800_000, "year"),
        ("CTC: 6 LPA", 600_000, None, "year"),
        ("INR 6,00,000 per annum", 600_000, None, "year"),
        ("₹25,000/month stipend", 25_000, None, "month"),
        ("CTC 10 lakhs", 1_000_000, None, "year"),
        # more formats
        ("Salary: ₹12–16 LPA", 1_200_000, 1_600_000, "year"),
        ("Rs. 4.5 LPA", 450_000, None, "year"),
        ("₹4 LPA fixed", 400_000, None, "year"),  # golden case 18
        ("Package of 12 LPA", 1_200_000, None, "year"),  # golden case 19
        ("Stipend ₹30k/mo", 30_000, None, "month"),
        ("Stipend: INR 25000 per month", 25_000, None, "month"),
        ("stipend of 20,000 per month", 20_000, None, "month"),  # pay word + stated period, no ₹
        ("CTC up to 1.2 crore", 12_000_000, None, "year"),
        ("₹ 8,00,000 - ₹ 10,00,000 p.a.", 800_000, 1_000_000, "year"),
        ("10-12 lakhs per annum", 1_000_000, 1_200_000, "year"),
        ("INR 50,000", 50_000, None, None),  # amount stated, period not: kept, never guessed
    ],
)
def test_parse_salary_text(text: str, lo: float, hi: float | None, period: str | None) -> None:
    raw = parse_salary_text(text)
    assert raw is not None
    assert (raw.min, raw.max, raw.period, raw.currency) == (lo, hi, period, "INR")
    assert raw.is_estimated is False


@pytest.mark.parametrize(
    "text",
    [
        "Competitive salary",
        "Best in industry compensation",
        "Salary as per company norms",
        "2-4 years of experience",  # numbers without currency/unit/pay context
        "Join a team of 250 engineers across 3 offices",
        "Python 3.10, Django 4",
        "",
        None,
    ],
)
def test_no_salary(text: str | None) -> None:
    assert parse_salary_text(text) is None
    assert normalize_salary(parse_salary_text(text)).kind == SalaryKind.UNDISCLOSED


def _raw(lo, hi, *, currency="INR", period="year", estimated=False) -> SalaryRaw:
    return SalaryRaw(lo, hi, currency, period, estimated, "test")


def test_kinds_and_annualisation() -> None:
    rng = normalize_salary(_raw(600_000, 800_000))
    assert (rng.kind, rng.annual_inr_min, rng.annual_inr_max) == (SalaryKind.RANGE, 600_000, 800_000)

    same = normalize_salary(_raw(700_000, 700_000))
    assert same.kind == SalaryKind.EXACT

    one = normalize_salary(_raw(None, 900_000))
    assert (one.kind, one.min, one.annual_inr_max) == (SalaryKind.EXACT, None, 900_000)

    monthly = normalize_salary(_raw(25_000, None, period="month"))
    assert (monthly.kind, monthly.annual_inr_min) == (SalaryKind.EXACT, 300_000)  # month ×12

    swapped = normalize_salary(_raw(900_000, 600_000))
    assert (swapped.min, swapped.max) == (600_000, 900_000)


def test_estimated_is_kept_but_flagged() -> None:
    """Adzuna salary_is_predicted=1 → ESTIMATED (golden case 27); scoring/display ignore it later."""
    est = normalize_salary(_raw(500_000, 700_000, estimated=True))
    assert est.kind == SalaryKind.ESTIMATED
    assert est.min == 500_000


def test_non_inr_and_unknown_periods_are_not_annualised() -> None:
    usd = normalize_salary(_raw(100_000, 120_000, currency="USD"))
    assert (usd.kind, usd.currency, usd.annual_inr_min) == (SalaryKind.RANGE, "USD", None)
    hourly = normalize_salary(_raw(500, None, period="hour"))
    assert hourly.annual_inr_min is None
    no_period = normalize_salary(_raw(50_000, None, period=None))
    assert no_period.annual_inr_min is None


def test_is_stipend() -> None:
    assert is_stipend("₹25,000/month stipend")
    assert not is_stipend("CTC 10 lakhs")
