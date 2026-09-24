"""Graduation-batch years and immediate-joiner markers (HANDOFF §7 step 7, §8 Availability)."""

from __future__ import annotations

import re

from veyra.config.models import BatchRules
from veyra.normalize.text import find_any, sentences

_YEAR = r"20[1-3]\d"
_RANGE = re.compile(rf"(?<!\d)({_YEAR})\s*(?:-|–|—|to)\s*({_YEAR}|\d\d)(?!\d)", re.IGNORECASE)
_SINGLE = re.compile(rf"(?<![\d-])({_YEAR})(?![\d])")
_BATCH_CONTEXT = re.compile(
    r"(?<![\w])(?:batch(?:es)?|graduat\w*|grads?|pass(?:ed|ing)?[ -]?outs?|pass(?:ing)?\s+year|"
    r"year\s+of\s+(?:passing|graduation)|yop|class\s+of|convocation)(?![\w])",
    re.IGNORECASE,
)
_CONTEXT_WINDOW = 40
_MAX_RANGE_SPAN = 6


def batch_years(text: str | None) -> tuple[int, ...]:
    """Explicit graduation years, sorted. 'Open to 2025 and 2026 graduates' → (2025, 2026);
    '2024–2026 batch' → (2024, 2025, 2026). Years far from batch/graduate/pass-out wording are ignored."""
    if not text:
        return ()
    years: set[int] = set()
    for sentence in sentences(text):
        if not _BATCH_CONTEXT.search(sentence):
            continue
        taken: list[tuple[int, int]] = []
        for m in _RANGE.finditer(sentence):
            if not _near_context(sentence, m.start(), m.end()):
                continue
            lo = int(m.group(1))
            hi_raw = m.group(2)
            hi = int(hi_raw) if len(hi_raw) == 4 else (lo // 100) * 100 + int(hi_raw)
            if lo <= hi <= lo + _MAX_RANGE_SPAN:
                years.update(range(lo, hi + 1))
                taken.append(m.span())
        for m in _SINGLE.finditer(sentence):
            if any(a <= m.start() < b for a, b in taken):
                continue
            if _near_context(sentence, m.start(), m.end()):
                years.add(int(m.group(1)))
    return tuple(sorted(years))


def _near_context(sentence: str, start: int, end: int) -> bool:
    """Context word within the window, allowing a list of years in between ('2024, 2025 and 2026 batch')."""
    lo = max(0, start - _CONTEXT_WINDOW)
    hi = end + _CONTEXT_WINDOW
    # Extend across a run of years/connectors so the last year of a list still sees the context word.
    tail = re.match(rf"(?:\s*(?:,|/|&|and|or|-|–|to)?\s*{_YEAR})*", sentence[end:])
    head = re.search(rf"(?:{_YEAR}\s*(?:,|/|&|and|or|-|–|to)?\s*)*$", sentence[:start])
    hi += tail.end() if tail else 0
    lo = max(0, lo - (len(head.group(0)) if head else 0))
    return bool(_BATCH_CONTEXT.search(sentence[lo:hi]))


def immediate_joiner(text: str | None, rules: BatchRules) -> bool:
    """Markers are phrase prefixes: 'immediate joiner' also covers 'immediate joiners'."""
    return bool(text) and find_any(rules.immediate_joiner_markers, text) is not None
