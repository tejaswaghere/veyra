"""Title cleaning and role-tier matching (HANDOFF §8 Role, §7 steps 2–4)."""

from __future__ import annotations

import re

from veyra.config.models import Gates, Roles
from veyra.models import RoleTier
from veyra.normalize.text import compile_any, find_all, find_any, fold

# Employment / programme noise removed before role matching, so "AI/ML Intern (6 months, PPO)" → "ai/ml".
_EMPLOYMENT = re.compile(
    r"(?<![\w])(?:"
    r"internships?|interns?|trainees?|apprentices?(?:hip)?|"
    r"full[ -]?time|part[ -]?time|contract(?:ual)?|temporary|permanent|"
    r"\d+\s*(?:-\s*\d+\s*)?months?|ppo|pre[ -]?placement(?: offer)?|"
    r"20\d\d(?:\s*batch)?|summer|winter|remote|hybrid|on[ -]?site"
    r")(?![\w])",
    re.IGNORECASE,
)
# Trailing/inline level numerals: "Engineer III", "SDE-2", "Level 1".
_LEVEL_NUMERAL = re.compile(r"(?<![\w])(?:level\s*)?(?:i{1,3}|iv|v|[1-5])(?![\w+])", re.IGNORECASE)
_PUNCT_RUNS = re.compile(r"(?:\s+[-|]+\s*|\s*[-|]+\s+|\s*[,:;]\s*)+")  # separators, not "back-end"
_EMPTY_PARENS = re.compile(r"[(\[]\s*[)\]]")

_INTERN_EMPLOYMENT_TYPES = {"intern", "internship", "apprentice", "apprenticeship"}
_INTERN_TITLE = re.compile(r"(?<![\w])(?:internships?|interns?|apprentices?(?:hip)?)(?![\w])", re.IGNORECASE)
_PPO = re.compile(
    r"(?<![\w])(?:ppo|pre[ -]?placement offers?|"
    r"(?:conversion|convert(?:ed)?|converted)\s+(?:in)?to\s+(?:a\s+)?full[ -]?time|"
    r"full[ -]?time\s+conversion)(?![\w])",
    re.IGNORECASE,
)


def clean_title(title: str, gates: Gates) -> str:
    """Lowercase title with seniority, level and employment tokens stripped (§8).

    Seniority words inside a `seniority_exceptions` phrase ("member of technical staff") are kept.
    """
    t = fold(title)
    keep = [m.span() for m in find_all(gates.seniority_exceptions, t)]

    def drop_seniority(m: re.Match[str]) -> str:
        return m.group(0) if any(a <= m.start() < b for a, b in keep) else " "

    rx_senior = compile_any(gates.seniority_reject)
    if rx_senior is not None:
        t = rx_senior.sub(drop_seniority, t)
    t = _EMPLOYMENT.sub(" ", t)
    t = _LEVEL_NUMERAL.sub(" ", t)
    t = _EMPTY_PARENS.sub(" ", t)
    t = _PUNCT_RUNS.sub(" - ", t)
    t = re.sub(r"\s*/\s*", "/", t)  # "senior/software" after stripping → "/software"
    t = re.sub(r"\s+", " ", t)
    return t.strip(" -/,()")


def role_tier(title_clean: str, roles: Roles, raw_title: str | None = None) -> tuple[RoleTier, str | None]:
    """First matching tier in order primary → adjacent → backup → ambiguous; returns the matched text.
    With no match, a `roles.programme` word in the raw title ("Graduate Trainee", whose programme words are
    stripped from the clean title) still makes it ambiguous."""
    tiers: list[tuple[RoleTier, list[str]]] = [
        (RoleTier.PRIMARY, roles.primary),
        (RoleTier.ADJACENT, roles.adjacent),
    ]
    if roles.include_backup_roles:
        tiers.append((RoleTier.BACKUP, roles.backup))
    tiers.append((RoleTier.AMBIGUOUS, roles.ambiguous))
    for tier, patterns in tiers:
        m = find_any(patterns, title_clean)
        if m:
            return tier, m.group(0)
    m = find_any(roles.programme, fold(raw_title), whole_word=True) if raw_title else None
    if m:
        return RoleTier.AMBIGUOUS, m.group(0)
    return RoleTier.NONE, None


def is_internship(title: str, employment_type: str | None = None) -> bool:
    """Internships and apprenticeships (not full-time 'trainee' programmes)."""
    if employment_type and employment_type.lower() in _INTERN_EMPLOYMENT_TYPES:
        return True
    return bool(_INTERN_TITLE.search(title))


def is_early_career_title(title: str, gates: Gates) -> bool:
    """Graduate / trainee / apprentice / campus / new-grad wording in the title (entry-level title tokens or
    fresher markers)."""
    words = [*gates.entry_level_title_tokens, *gates.experience.fresher_markers]
    return bool(find_any(words, fold(title), whole_word=True))


def has_ppo(*texts: str | None) -> bool:
    """Pre-placement offer / conversion to full-time mentioned in the title or JD."""
    return any(t and _PPO.search(t) for t in texts)
