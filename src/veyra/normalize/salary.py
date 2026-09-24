"""Salary parsing and annualisation (HANDOFF §9). Parse only what the source states; never infer.

A number is only a salary when it carries a currency (₹/Rs/INR), an Indian unit (LPA/lakh/crore), or sits
right after a pay word (salary/CTC/stipend/package/compensation) *with* a stated period. "Competitive" and
friends are UNDISCLOSED. An amount without a stated or implied period is kept but not annualised.
"""

from __future__ import annotations

import re

from veyra.models import Salary, SalaryKind, SalaryRaw

LAKH = 100_000
CRORE = 10_000_000

_CURRENCY = r"(?P<cur>₹|rs\.?|inr)"
_AMOUNT = r"\d+(?:,\d+)*(?:\.\d+)?"
_UNIT = r"(?:lpa|lakhs?(?:\s+per\s+annum)?|lacs?|lac|l(?![a-z])|crores?|cr(?![a-z])|k(?![a-z]))"
_PERIOD = (
    r"(?P<period>per\s+annum|p\.?\s?a\.?(?![a-z])|per\s+year|a\s+year|/\s*(?:yr|year|annum)|annual(?:ly)?|"
    r"per\s+month|a\s+month|/\s*(?:mo|month)|monthly|p\.?\s?m\.?(?![a-z]))"
)
_SALARY = re.compile(
    rf"(?:{_CURRENCY}\s*)?"
    rf"(?P<a>{_AMOUNT})\s*(?P<ua>{_UNIT})?"
    rf"(?:\s*(?:-|–|—|to)\s*(?:₹|rs\.?|inr)?\s*(?P<b>{_AMOUNT})\s*(?P<ub>{_UNIT})?)?"
    rf"(?:\s*(?:inr|rupees))?"
    rf"(?:\s*{_PERIOD})?",
    re.IGNORECASE,
)
_PAY_WORD = re.compile(
    r"(?:salary|ctc|stipend|package|compensation|pay|remuneration)"
    r"(?:\W+(?:of|is|upto|up\s+to|around|approx|about))*\W{0,5}$",
    re.IGNORECASE,
)
_STIPEND = re.compile(r"stipend", re.IGNORECASE)


def _unit_factor(unit: str | None) -> float:
    if not unit:
        return 1.0
    u = unit.lower().strip()
    if u.startswith(("lpa", "lakh", "lac")) or u == "l":
        return LAKH
    if u.startswith("cr"):
        return CRORE
    if u == "k":
        return 1_000
    return 1.0


def _period(match: re.Match[str], unit: str | None) -> str | None:
    p = (match.group("period") or "").lower().replace(" ", "")
    if p:
        return "month" if any(x in p for x in ("month", "mo", "pm", "p.m")) else "year"
    if unit and unit.lower().startswith(("lpa", "lakh", "lac", "l", "cr")):
        return "year"  # Indian CTC in lakhs/crores is annual by convention
    return None


def parse_salary_text(text: str | None) -> SalaryRaw | None:
    """First explicit salary statement in `text` (INR only), or None."""
    if not text:
        return None
    for m in _SALARY.finditer(text):
        unit_a, unit_b = m.group("ua"), m.group("ub")
        unit = unit_b or unit_a
        before = text[max(0, m.start() - 25) : m.start()]
        has_currency = m.group("cur") is not None or bool(re.search(r"(?:inr|rupees)", m.group(0), re.I))
        has_indian_unit = bool(unit) and unit.lower() != "k"
        pay_context = bool(_PAY_WORD.search(before))
        if not (has_currency or has_indian_unit or (pay_context and m.group("period"))):
            continue
        a = float(m.group("a").replace(",", "")) * _unit_factor(unit_a or unit_b)
        b = float(m.group("b").replace(",", "")) * _unit_factor(unit_b) if m.group("b") else None
        if a <= 0 or (a < 1000 and not unit):
            continue  # "₹5" / "Rs 1" noise
        period = _period(m, unit)
        return SalaryRaw(
            min=a,
            max=b,
            currency="INR",
            period=period,  # type: ignore[arg-type]
            is_estimated=False,
            source_field="description",
        )
    return None


def is_stipend(text: str | None) -> bool:
    return bool(text and _STIPEND.search(text))


_ANNUAL_FACTOR = {"year": 1, "month": 12}


def normalize_salary(raw: SalaryRaw | None) -> Salary:
    if raw is None or (raw.min is None and raw.max is None):
        return Salary(SalaryKind.UNDISCLOSED, None, None, None, None, None, None, None)
    lo, hi = raw.min, raw.max
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo
    if raw.is_estimated:
        kind = SalaryKind.ESTIMATED
    elif lo is not None and hi is not None:
        kind = SalaryKind.EXACT if lo == hi else SalaryKind.RANGE
    else:
        kind = SalaryKind.EXACT
    factor = _ANNUAL_FACTOR.get(raw.period or "") if (raw.currency or "").upper() == "INR" else None
    return Salary(
        kind=kind,
        min=lo,
        max=hi,
        currency=raw.currency,
        period=raw.period,
        annual_inr_min=lo * factor if factor and lo is not None else None,
        annual_inr_max=hi * factor if factor and hi is not None else None,
        source_field=raw.source_field,
    )


def _num(v: float) -> str:
    return f"{round(v, 1):g}"


def salary_display(s: Salary, *, internship: bool = False) -> str | None:
    """Short display of a *stated* salary ('₹6–8 LPA', 'Stipend ₹25k/mo', 'USD 90,000–120,000/year').
    None when undisclosed or estimated: estimates are never shown (§9)."""
    if s.kind in (SalaryKind.UNDISCLOSED, SalaryKind.ESTIMATED):
        return None
    vals = [v for v in (s.min, s.max) if v is not None]
    if (s.currency or "").upper() == "INR" and s.period == "year":
        text = f"₹{'–'.join(_num(v / LAKH) for v in vals)} LPA"
    elif (s.currency or "").upper() == "INR" and s.period == "month":
        text = f"₹{'–'.join(_num(v / 1000) + 'k' for v in vals)}/mo"
    else:
        cur = "₹" if (s.currency or "").upper() == "INR" else f"{s.currency or '?'} "
        text = f"{cur}{'–'.join(f'{v:,.0f}' for v in vals)}" + (f"/{s.period}" if s.period else "")
    return f"Stipend {text}" if internship else text
