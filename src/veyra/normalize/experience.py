"""Experience requirements from JD text (HANDOFF §7 "Experience parsing").

- Patterns: `N+ yrs/years`, `N-M`, `N to M`, `minimum/at least N`,
  `N years of (relevant|professional)? experience`.
- A number only counts when `experience|exp|yrs` appears within ~60 chars of it, when a
  required/preferred marker follows it directly ("3+ years preferred" – golden case 6's wording), or
  when its shape alone says experience: a range or `N+` ("3-5 years ·"), `N years of/in X`
  ("8 years in Data Science"), `Skill: N years`, or the `yrs` abbreviation ("6 to 10yrs").
- Age/tenure/degree/bond phrases are ignored ("years old", "5 years of history", "4-year degree",
  "2 years bond").
- Qualifier = the nearest preferred/required marker in the same sentence; a bare statement is required.
- With several statements, the lowest *required* minimum wins; evidence is that statement's sentence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from veyra.config.models import ExperienceMarkers
from veyra.models import ExperienceReq
from veyra.normalize.text import compile_any, find_all, find_any, sentences

_WORDS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
          "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15}  # fmt: skip
_NUM = r"(?:\d{1,2}(?:\.\d)?|" + "|".join(_WORDS) + r")"
_UNIT = r"(?:years?|yrs?)(?![\w])"
_STATEMENT = re.compile(
    rf"(?<![\w.])(?P<lead>(?:minimum|min\.?|at\s+least|over|more\s+than)\s+(?:of\s+)?)?"
    rf"(?:(?P<lo>{_NUM})\s*(?:[-–—]|to)\s*(?P<hi>{_NUM})\s*\+?|(?P<n>{_NUM})\s*(?P<plus>\+)?)"
    rf"\s*(?:\(\s*{_NUM}\s*\)\s*)?{_UNIT}",
    re.IGNORECASE,
)
_CONTEXT = re.compile(r"(?<![\w])(?:experience[ds]?|exp|yrs?)(?![\w])", re.IGNORECASE)
_CONTEXT_WINDOW = 60
_OF_IN_AFTER = re.compile(r"^\s+(?:of|in)\s", re.IGNORECASE)  # "8 years in Data Science"
_LABEL_BEFORE = re.compile(r":\s*$")  # "Python: 5 years"
# Phrases right after the unit that make it about age, tenure or a degree, not work experience.
_TRAP_AFTER = re.compile(
    r"^\s*(?:old|of\s+age|of\s+(?:our\s+)?(?:history|existence|operations?|legacy|heritage|excellence|"
    r"innovation|growth|service|track\s+record|study|studies|education|schooling)|"
    r"in\s+(?:business|operation|the\s+market|college|university|school)|"
    r"(?:service\s+)?(?:bond|agreement|contract|commitment|lock[ -]?in)|ago(?![\w])|later(?![\w])|from\s+now|"
    r"(?:bachelor'?s?|master'?s?|undergraduate|full[ -]time\s+)?(?:degree|course|program(?:me)?|diploma))",
    re.IGNORECASE,
)
_TRAP_BEFORE = re.compile(
    r"(?<![\w])(?:founded|established|since|for\s+(?:over|more\s+than)|we\s+have|company\s+has|"
    r"with\s+a\s+history\s+of|(?:bond|agreement|contract|commitment|duration|tenure|period)(?:\s+(?:of|for))?|"
    r"aged?|ages|within|after|in\s+the\s+(?:last|past|next)|last|past|next)"
    r"\s*:?\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _Statement:
    min_years: float
    max_years: float | None
    requirement: str  # "required" | "preferred"
    sentence: str


def _num(s: str) -> float:
    s = s.lower()
    return float(_WORDS[s]) if s in _WORDS else float(s)


def _qualifier(sentence: str, start: int, end: int, markers: ExperienceMarkers) -> str:
    """Nearest marker (by character distance to the statement) decides; none → required."""
    best: tuple[int, str] | None = None
    for kind, patterns in (("preferred", markers.preferred_markers), ("required", markers.required_markers)):
        for m in find_all(patterns, sentence, whole_word=True):
            dist = start - m.end() if m.end() <= start else (m.start() - end if m.start() >= end else 0)
            if best is None or dist < best[0]:
                best = (dist, kind)
    return best[1] if best else "required"


def _qualified_directly(after: str, markers: ExperienceMarkers) -> bool:
    """'3+ years preferred' / '2 years required': a marker right after the unit.

    Only punctuation and 'is'/'are' may sit between the unit and the marker.
    """
    rest = re.sub(r"^[\s,:()-]*(?:(?:is|are)\s+)?", "", after)[:25]
    m = find_any([*markers.preferred_markers, *markers.required_markers], rest, whole_word=True)
    return m is not None and m.start() == 0


def _shaped_like_experience(m: re.Match[str], sentence: str) -> bool:
    """No 'experience' word nearby, but the statement's form only ever means experience (traps aside)."""
    return (
        m.group("lo") is not None
        or m.group("plus") is not None
        or m.group(0).lower().endswith(("yr", "yrs"))
        or bool(_OF_IN_AFTER.match(sentence[m.end() :]))
        or bool(_LABEL_BEFORE.search(sentence[: m.start()]))
    )


def _statements(sentence: str, markers: ExperienceMarkers) -> list[_Statement]:
    out = []
    for m in _STATEMENT.finditer(sentence):
        if _TRAP_AFTER.match(sentence[m.end() :]) or _TRAP_BEFORE.search(sentence[: m.start()]):
            continue
        window = sentence[max(0, m.start() - _CONTEXT_WINDOW) : m.end() + _CONTEXT_WINDOW]
        if not (
            _CONTEXT.search(window)
            or _qualified_directly(sentence[m.end() :], markers)
            or _shaped_like_experience(m, sentence)
        ):
            continue
        if m.group("lo") is not None:
            lo, hi = _num(m.group("lo")), _num(m.group("hi"))
            lo, hi = min(lo, hi), max(lo, hi)
        else:
            lo, hi = _num(m.group("n")), None  # "over/more than N" is kept as N: never round up to a reject
        if lo > 40:
            continue
        out.append(_Statement(lo, hi, _qualifier(sentence, m.start(), m.end(), markers), sentence))
    return out


def parse_experience(
    text: str | None, markers: ExperienceMarkers, *, hard_reject_min_years: int
) -> ExperienceReq:
    """`text` is title + JD.

    `conflict` = fresher markers present *and* a required minimum ≥ the hard-reject line.
    """
    if not text:
        return ExperienceReq(None, None, "unspecified", (), False, None)

    fresher = _fresher_signals(text, markers)
    statements = [st for s in sentences(text) for st in _statements(s, markers)]
    required = [s for s in statements if s.requirement == "required"]
    chosen_pool = required or [s for s in statements if s.requirement == "preferred"]
    if not chosen_pool:
        return ExperienceReq(None, None, "unspecified", fresher, False, None)

    chosen = min(chosen_pool, key=lambda s: (s.min_years, s.max_years if s.max_years is not None else 99))
    is_hard = chosen.requirement == "required" and chosen.min_years >= hard_reject_min_years
    conflict = bool(fresher) and is_hard
    return ExperienceReq(
        min_years=chosen.min_years,
        max_years=chosen.max_years,
        requirement=chosen.requirement,  # type: ignore[arg-type]
        fresher_signals=fresher,
        conflict=conflict,
        evidence=chosen.sentence,
    )


def _fresher_signals(text: str, markers: ExperienceMarkers) -> tuple[str, ...]:
    rx = compile_any(markers.fresher_markers, whole_word=True)
    if rx is None:
        return ()
    seen: list[str] = []
    for m in rx.finditer(text):
        word = m.group(0).lower()
        if word not in seen:
            seen.append(word)
    # "0-1 years" / "0 years" is an explicit fresher signal too.
    if re.search(rf"(?<![\w.])0\s*(?:[-–—]|to)\s*1\s*{_UNIT}|(?<![\w.])0\s*{_UNIT}", text, re.IGNORECASE):
        seen.append("0-1 years")
    return tuple(seen)
