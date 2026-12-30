"""Conservative clause extraction for offline evaluation. Keep the original supporting sentence."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal

from veyra.normalize.text import sentences

_WORDS = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
]
_N = r"(?:\d{1,3}(?:\.\d+)?|" + "|".join(_WORDS) + ")"
_RANGE = re.compile(
    rf"(?<![\w.])(?P<lo>{_N})(?:\s*(?:[-–—]|to)\s*(?P<hi>{_N}))?\s*(?P<plus>\+)?"
    r"\s*[- ]?\s*(?P<unit>years?|yrs?|yoe|months?|mos?)\b",
    re.I,
)
_PREFERRED = re.compile(
    r"\b(preferred|preferably|ideally|nice[- ]to[- ]have|bonus|desirable|a plus|optional|not required)\b",
    re.I,
)
_REQUIRED = re.compile(r"\b(mandatory|must|minimum|required|at least|essential)\b", re.I)
_DEGREE = re.compile(
    r"\b(master(?:[’']?s| degree)|mba|m\.?\s?tech|m\.?\s?sc|ph\.?d|doctorate|bachelor[’']?s?|b\.?\s?tech|"
    r"b\.?\s?e\.)\b",
    re.I,
)
_TRAP = re.compile(
    r"^(?:old|of age|of (?:history|service|innovation|operation|study|excellence|education)|in business|"
    r"bond|service (?:bond|agreement)|contract|commitment|degree|training|program|course|of training|"
    r"internship|apprenticeship|duration|ago|and above age)\b",
    re.I,
)
_SCOPE = re.compile(
    r"\b(?:exp(?:erience[ds]?)?|professional|work(?:ing)?|industry|hands.on|employment|developing|building|"
    r"programming|python|java|engineering|sql)\b",
    re.I,
)


@dataclass(frozen=True)
class Requirement:
    kind: str
    evidence: str
    minimum: int | None = None
    preferred: bool = False
    path: int = 0
    upper_only: bool = False


def sections(text: str, *, discovery=False):
    """Scope short headings until the next recognized section. Never use company prose as skill proof."""
    section = "body"
    for line in text.splitlines():
        line = line.strip(" \t•\uf0b7*")
        head = line.strip(" :?").lower().replace("’", "'")
        if not head:
            continue
        if discovery:
            if head in {"strong differentiators", "differentiators", "what sets you apart"}:
                section = "preferred"
                continue
            if head in {"what you'll need", "what you need", "who you are"}:
                section = "required"
                continue
            if head in {"your role", "your contribution", "mindset", "your growth"}:
                section = "body"
                continue
            if section == "ignore" and re.match(r"we (?:are|'re) (?:looking for|seeking)\b", head):
                section = "body"
        if len(head) < 70:
            if re.fullmatch(
                r"about (?:us|the company|our company)|company (?:overview|profile)|who we are|benefits|"
                r"why (?:join us|[a-z0-9.]+)|our culture & values|"
                r"perks(?: and benefits)?|what (?:we offer|you'll gain)",
                head,
            ):
                section = "ignore"
                continue
            if re.fullmatch(
                r"(?:preferred|optional|bonus|(?:nice|good)[- ]to[- ]have)"
                r"(?: qualifications| skills| requirements|"
                r"s)?",
                head,
            ):
                section = "preferred"
                continue
            if re.fullmatch(
                r"(?:minimum |basic |required |mandatory |essential |technical )?(?:requirements|skills|"
                r"qualifications|experience|eligibility)|what (?:it takes|we're looking for|you bring)|"
                r"must[- ]haves?|core skills & eligibility|required skills & experience|"
                r"what you'll bring(?: to the role)?|"
                r"we'd love to hear from you,? if you have",
                head,
            ):
                section = "required"
                continue
            if re.fullmatch(
                r"job snapshot|role summary|what you'll be doing|"
                r"the role|(?:key )?responsibilities|what you(?:'ll| will) do|job description|about the role",
                head,
            ):
                section = "body"
                continue
        for sentence in sentences(line):
            if section != "ignore" or _REQUIRED.search(sentence):
                yield sentence, section if section != "ignore" else "body"


def preferred(text: str, section: str) -> bool:
    if re.search(r"\b(not required|not mandatory|optional)\b", text, re.I):
        return True
    if _PREFERRED.search(text):
        return True
    return section == "preferred" and not _REQUIRED.search(text)


def months(value: str, unit: str) -> int:
    n = Decimal(_WORDS.index(value) if value in _WORDS else value)
    return int((n * (1 if unit.startswith("mo") else 12)).to_integral_value(rounding=ROUND_CEILING))


def qualifications(sentence: str, section: str = "body", *, discovery=False) -> list[Requirement]:
    """An OR between two explicit credentials or durations separates paths. Python or SQL does not."""
    text = sentence.lower()
    if discovery:
        text = re.sub(r"(\d+)\s+or more\s+(?=years?\b|months?\b|yrs?\b)", r"\1+ ", text)
    branches = re.split(r"\s+or\s+", text)
    if len(branches) < 2 or not all(
        _RANGE.search(b) or _DEGREE.search(b) or "internship experience" in b for b in branches
    ):
        branches = [text]
    alternative_evidence = (
        len(branches) == 1
        and re.search(r"\bor\b", text)
        and re.search(r"\b(coursework|research|open.source|hackathons?|projects?)\b", text)
    )
    result = []
    for path, branch in enumerate(branches):
        clauses = re.split(
            r"[,;]|\band\b(?=\s+(?:(?:at least|minimum|must have)\s+)?"
            + _N
            + r"\s*[-+ ]?\s*(?:years?|months?|yoe|yrs?))",
            branch,
        )
        for clause in clauses:
            optional = preferred(clause, section)
            degree = _DEGREE.search(clause)
            if degree and re.search(r"bachelor|b\.?\s?tech|undergraduate", clause):
                result.append(Requirement("undergraduate", sentence, None, optional, path))
            if degree and not re.search(r"bachelor|b\.?\s?tech|undergraduate|equivalent experience", clause):
                result.append(Requirement("postgraduate", sentence, None, optional, path))
            if re.search(
                r"\b(?:previous|prior|extensive|relevant) internships?\b|(?<!non-)\binternship experience\b",
                clause,
            ) and not re.search(r"\bno (?:prior |previous )?intern", clause):
                kind = "project_path" if alternative_evidence else "prior_internship"
                result.append(Requirement(kind, sentence, None, optional, path))
            if re.search(r"\b(?:one|she|he|they|our founder)\b.{0,95}\b(?:has|have) been working\b", clause):
                continue
            for match in _RANGE.finditer(clause):
                before = clause[: match.start()].rstrip()
                after = clause[match.end() :].lstrip(" .:-")
                if re.search(
                    r"\b(?:founded|company has|years? of history|operating for|health screening|training "
                    r"lasts|product launched)\b",
                    clause,
                ):
                    continue
                if (
                    re.match(r"back\b", after)
                    or _TRAP.match(after)
                    or re.search(
                        r"\b(?:health screening|aged?|bond|founded|established|duration|training|tenure|for "
                        r"over|company has|last|past|next|internship for)\s*(?:of|is|for|:)?$",
                        before,
                    )
                ):
                    continue
                unit = match["unit"]
                if unit != "yoe" and not (
                    _SCOPE.search(clause)
                    or match["plus"]
                    or match["hi"]
                    or _REQUIRED.search(clause)
                    or _PREFERRED.search(clause)
                ):
                    continue
                if unit.startswith("mo") and (
                    not _SCOPE.search(clause)
                    or (re.search(r"\binternship\b", after) and "experience" not in after)
                ):
                    continue
                if re.search(r"\b(?:internship|training|program|bond)\b", before) and not _SCOPE.search(
                    clause
                ):
                    continue
                upper = bool(re.search(r"\b(up to|at most|maximum(?: of)?|no more than)$", before))
                kind = "professional"
                if re.search(r"\binternship experience", after) and "non-internship" not in after:
                    kind = "internship"
                elif re.match(
                    r"(?:of |in )?(?:hands.on )?(?:python|java|sql|c\+\+|pytorch|aws|react)\b", after
                ) or re.search(r"(?:python|java|sql|aws):$", before):
                    kind = "skill_tenure"
                elif "personal projects" in clause:
                    kind = "project_path"
                amount = months(match["lo"], unit)
                if re.search(r"\b(?:more than|over)$", before):
                    amount += 1
                result.append(Requirement(kind, sentence, amount, optional, path, upper))
    return result
