"""Level ladders and multi-level titles (HANDOFF §3.2 level_ladders, §7 steps 4–5).

Precedence: bank ladder (for bank companies) → MTS-style → roman/numeric → entry-level title tokens.
Within one ladder, the most severe outcome wins ("AVP – Analyst" is reject, not entry).
"""

from __future__ import annotations

import re

from veyra.config.models import Gates
from veyra.models import Level
from veyra.normalize.text import compile_any, find_any, fold

_SEVERITY = {"entry": 0, "review": 1, "reject": 2}

# A level numeral attached to a role noun: "Engineer III", "SDE-2", "Software Engineer - I", "Level 2".
_NUMERAL_AFTER_ROLE = re.compile(
    r"(?<![\w])(?:engineer|developer|scientist|analyst|sde|programmer|specialist|consultant|"
    r"administrator|tester|level)\s*[-,]?\s*(?P<lvl>[ivx]+|\d)(?![\w+])",
    re.IGNORECASE,
)
_ROLE_NOUN = re.compile(
    r"(?<![\w])(?:engineer|developer|scientist|analyst|programmer|designer)", re.IGNORECASE
)


def _most_severe(ladder: dict[str, str], text: str, *, whole_word: bool) -> tuple[Level, str] | None:
    best: tuple[Level, str] | None = None
    for pattern, outcome in ladder.items():
        m = find_any((pattern,), text, whole_word=whole_word)
        if m and (best is None or _SEVERITY[outcome] > _SEVERITY[best[0]]):
            best = (outcome, m.group(0))  # type: ignore[assignment]
    return best


def _roman(ladder: dict[str, str], text: str) -> tuple[Level, str] | None:
    best: tuple[Level, str] | None = None
    for m in _NUMERAL_AFTER_ROLE.finditer(text):
        numeral = m.group("lvl").lower()
        outcome = next((o for key, o in ladder.items() if re.fullmatch(key, numeral, re.IGNORECASE)), None)
        if outcome and (best is None or _SEVERITY[outcome] > _SEVERITY[best[0]]):
            best = (outcome, m.group(0))  # type: ignore[assignment]
    return best


def title_level(title: str, company_id: str | None, gates: Gates) -> tuple[Level, str | None]:
    """(level, evidence) for a raw title. `unknown` when nothing on any ladder applies."""
    t = fold(title)
    ladders = gates.level_ladders
    if company_id and company_id in ladders.bank.companies:
        hit = _most_severe(ladders.bank.titles, t, whole_word=True)
        if hit:
            return hit
    for hit in (_most_severe(ladders.mts_style, t, whole_word=True), _roman(ladders.roman, t)):
        if hit:
            return hit
    m = find_any(gates.entry_level_title_tokens, t, whole_word=True)
    if m:
        return "entry", m.group(0)
    return "unknown", None


def is_multi_level(title: str, gates: Gates) -> bool:
    """'Senior/Software Engineer', 'Principal/Senior/Software Engineer', 'Software Engineer/Senior Software
    Engineer': a slash alternation offering a non-senior option. 'AI/ML Senior Engineer' is not one."""
    parts = [p.strip() for p in fold(title).split("/") if p.strip()]
    if len(parts) < 2:
        return False
    rx = compile_any(gates.seniority_reject)
    if rx is None:
        return False
    senior = [bool(rx.search(p)) for p in parts]
    if not any(senior) or all(senior):
        return False
    senior_only = any(s and not rx.sub("", p).strip(" .-,") for p, s in zip(parts, senior, strict=True))
    non_senior_full_title = any(not s and _ROLE_NOUN.search(p) for p, s in zip(parts, senior, strict=True))
    return senior_only or non_senior_full_title


def entry_title_token(title: str, gates: Gates) -> str | None:
    m = find_any(gates.entry_level_title_tokens, fold(title), whole_word=True)
    return m.group(0) if m else None
