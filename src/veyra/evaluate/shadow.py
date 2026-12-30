"""Local candidate comparison. Never send this result to public state or a messaging provider."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from veyra.candidate import CandidateProfile
from veyra.config import VeyraConfig
from veyra.evaluate.gate import gate
from veyra.evaluate.requirements import Requirement, preferred, qualifications, sections
from veyra.models import NormalizedJob, RoleTier, SalaryKind
from veyra.normalize.batch import batch_years
from veyra.normalize.dates import parse_deadline, parse_iso
from veyra.normalize.skills import match_skills
from veyra.normalize.titles import is_early_career_title

_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_START = re.compile(
    r"\b(?:start(?:s|ing| date)?|join(?:ing)?(?: date)?|available from|commenc(?:es|ing))\s*(?:in|by|from|"
    r"on|:|-)?\s*(?:\d{1,2}\s+)?(" + "|".join(_MONTHS) + r")[a-z]*[ ,/-]+(20\d\d)\b",
    re.I,
)
_OFF = re.compile(
    r"\b(?:video (?:creator|editor|production)|content (?:writer|creator|creation)|digital marketing|sales "
    r"executive|customer (?:support|success)|business development|revenue operations|technical presales|"
    r"gtm engineer)\b",
    re.I,
)
_EARLY = re.compile(
    r"\b(?:freshers? (?:welcome|can apply|eligible)|no (?:prior |previous )?experience (?:is )?(?:required|"
    r"needed)|open to freshers|new graduates? welcome)\b",
    re.I,
)
_GRADE = re.compile(
    r"\b(?:cgpa|gpa)\s*(?:of|at least|minimum|:|>=|≥)?\s*(\d+(?:\.\d+)?)(?:\s*/\s*(\d+))?", re.I
)
_MORE_SKILLS = (
    "c#",
    "javascript",
    "typescript",
    "react",
    "angular",
    "spring boot",
    "scala",
    ".net",
    "ruby",
    "php",
    "swift",
    "kotlin",
    "rust",
    "golang",
)
_RISK = {"SENIORITY", "LEVEL", "NON_TECHNICAL", "OFF_TARGET_ROLE", "OUTSIDE_INDIA"}


@dataclass(frozen=True)
class Finding:
    code: str
    evidence: str


@dataclass(frozen=True)
class Assessment:
    status: str
    lane: str
    blockers: tuple[Finding, ...]
    checks: tuple[Finding, ...]
    positives: tuple[Finding, ...]
    required: tuple[str, ...]
    optional: tuple[str, ...]
    confirmed: tuple[str, ...]
    requirements: tuple[Requirement, ...]


def _outcome(r: Requirement, profile: CandidateProfile, cutoff: int):
    if r.preferred:
        return "optional"
    if r.kind == "undergraduate":
        if re.search(r"pursuing|enrolled|student", r.evidence, re.I):
            return "pass" if profile.education.enrolled is True else "check"
        return "check"  # A scheduled graduation is not a completed degree.
    if r.kind == "postgraduate":
        if re.search(r"\b(b\.?tech|bachelor|bsc)\b", profile.education.degree, re.I):
            return "block"
        return "check"
    if r.kind == "prior_internship":
        if re.search(r"\b(relevant|extensive|internships? (?:in|with|at))\b", r.evidence, re.I):
            return "check"
        return (
            "pass"
            if any(x.kind == "internship" and x.review == "confirmed" for x in profile.employment.values())
            else "check"
        )
    if r.minimum is None:
        return "check"
    if not r.upper_only and r.minimum == 0:
        return "pass"
    if r.kind in {"skill_tenure", "project_path"}:
        return "check"
    if r.kind == "professional" and r.minimum >= cutoff and not r.upper_only:
        return "block"
    have = profile.internship_months if r.kind == "internship" else profile.professional_months
    if have is None:
        return "check"
    passes = have <= r.minimum if r.upper_only else have >= r.minimum
    return "pass" if passes else "block"


def _paths(reqs, profile, cutoff):
    groups = {}
    for r in reqs:
        status = _outcome(r, profile, cutoff)
        if status != "optional":
            groups.setdefault(r.path, []).append((status, r))
    if not groups:
        return []
    # OR chooses the best complete path. Within a path all requirements apply.
    return min(groups.values(), key=lambda path: max({"pass": 0, "check": 1, "block": 2}[s] for s, _ in path))


def assess(
    job: NormalizedJob, profile: CandidateProfile, cfg: VeyraConfig, *, now: datetime, discovery=False
) -> Assessment:
    raw = job.raw
    title = raw.title
    jd = (raw.description_text or "").strip()
    today = now.astimezone(ZoneInfo(cfg.rules.digest.timezone)).date()
    blocks = []
    checks = []
    positives = []
    requirements = []
    required = set()
    optional = set()
    used = set()

    def add(dest, code, quote):
        fact = Finding(code, quote)
        if fact not in dest:
            dest.append(fact)

    for reason in gate(job, cfg).reasons:
        if reason.code in _RISK:
            add(blocks, reason.code.lower(), reason.evidence)
        if reason.code in {"LEVEL_REVIEW", "MULTI_LEVEL_TITLE", "AMBIGUOUS_ROLE", "EXPERIENCE_IN_FULL_AD"}:
            add(checks, reason.code.lower(), reason.evidence)
    if _OFF.search(title):
        add(blocks, "unrelated_work", title)
    if job.role_tier in {RoleTier.BACKUP, RoleTier.AMBIGUOUS}:
        add(checks, "technical_scope", title)
    country = raw.extra.get("country")
    if cfg.profile.locations.reject_outside_india and not any(
        loc.country == "India" for loc in job.locations
    ):
        if (
            raw.source.startswith("lever:")
            and country
            and country != "IN"
            and not any(loc.remote == "global" for loc in job.locations)
        ):
            add(blocks, "outside_india", str(country))
        elif country != "IN":
            add(checks, "location", " / ".join(raw.locations_raw) or title)
    available = profile.availability
    start = available.internship_from if job.is_internship else available.full_time_from
    if job.is_internship:
        prefs = profile.preferences
        pay = job.salary
        monthly = (
            pay.period == "month"
            and pay.currency == "INR"
            and pay.kind in {SalaryKind.EXACT, SalaryKind.RANGE}
        )
        if monthly and (prefs.hard_minimum_inr_month or prefs.indicative_inr_month):
            threshold = prefs.hard_minimum_inr_month or prefs.indicative_inr_month
            if pay.min is None or pay.min < threshold:
                quote = next(
                    (s for s, _ in sections(jd, discovery=discovery) if "stipend" in s.lower()),
                    "Monthly amount from employer",
                )
                # A stated base or range in the description may omit other components.
                add(checks, "stipend", quote)
        elif prefs.hard_minimum_inr_month and not monthly:
            add(checks, "stipend_unknown", title)
        for sentence, _ in sections(jd, discovery=discovery):
            if (
                re.search(r"\b(?:on.site|onsite|in.office|from (?:the|our) office)\b", sentence, re.I)
                and available.onsite is not True
            ):
                add(checks, "onsite", sentence)
            if (
                re.search(r"\bfull.time (?:paid )?internship\b", sentence, re.I)
                and available.full_time_internship is not True
            ):
                add(checks, "full_time_internship", sentence)
    if job.is_internship and not cfg.profile.candidate.open_to_internships:
        add(blocks, "internship_disabled", title)
    if job.is_internship or is_early_career_title(title, cfg.rules.gates):
        add(positives, "early_career", title)
    for key in ("posting_expiry_date", "end_date"):
        value = raw.extra.get(key)
        if isinstance(value, str) and (dt := parse_iso(value).at) and dt.date() < today:
            add(blocks, "expired", value)
    if not jd or raw.description_is_partial:
        add(checks, "missing_description" if not jd else "partial_description", title)
    if jd and not re.search(
        r"\b(build|develop|implement|design|train|engineer|test|analyse|analyze|debug|code|programming|"
        r"model|pipeline|software|python|sql|api|apis|data science|machine learning)\w*\b",
        jd,
        re.I,
    ):
        add(checks, "technical_scope", title)
    for sentence, section in [(title, "title"), *sections(jd, discovery=discovery)]:
        lower = sentence.lower()
        soft = preferred(sentence, section)
        reqs = qualifications(sentence, section, discovery=discovery)
        requirements.extend(reqs)
        for status, r in _paths(reqs, profile, cfg.profile.experience.hard_reject_required_min_years * 12):
            if status == "block":
                add(blocks, r.kind, sentence)
            elif status == "check":
                add(checks, r.kind, sentence)
            elif r.minimum == 0 and not r.upper_only:
                add(positives, "early_career", sentence)
        if _EARLY.search(sentence):
            add(positives, "early_career", sentence)
        years = batch_years(sentence)
        if grad := re.search(
            r"graduat(?:e|ed|ion) (?:on or )?(?:by|before|no later than) ("
            + "|".join(_MONTHS)
            + r")[a-z]*[ ,]+(20\d\d)",
            lower,
        ):
            month = f"{grad[2]}-{_MONTHS.index(grad[1]) + 1:02d}"
            if not soft and profile.education.expected_graduation > month:
                add(blocks, "graduation_deadline", sentence)
            years = ()
        if re.search(r"\b(?:not eligible|excluded|except)\b", lower) and years:
            add(checks, "batch_exception", sentence)
            years = ()
        if years and not soft:
            if int(profile.education.expected_graduation[:4]) not in years:
                if re.search(r"by |before |after |or later|or earlier|since ", lower):
                    add(checks, "graduation_window", sentence)
                else:
                    add(blocks, "batch", sentence)
            else:
                add(positives, "batch", sentence)
        deadline = parse_deadline(sentence)
        if deadline and deadline < today:
            add(blocks, "expired", sentence)
        if re.search(r"applications? (?:are )?closed|no longer accepting applications", lower):
            add(blocks, "closed", sentence)
        if not soft:
            if re.search(r"\b(?:immediate join(?:ers?|ing)|join immediately|immediately available)\b", lower):
                if not start or not re.search(r"only|must|required|mandatory", lower):
                    add(checks, "immediate", sentence)
                elif start > today.strftime("%Y-%m"):
                    add(blocks, "immediate", sentence)
            if match := _START.search(sentence):
                month = f"{match[2]}-{_MONTHS.index(match[1].lower()) + 1:02d}"
                if not start:
                    add(checks, "start", sentence)
                elif month < start:
                    add(blocks, "start", sentence)
                else:
                    add(positives, "start", sentence)
            if job.is_internship and (
                span := re.search(
                    r"\b(\d+)[ -]months?\b.{0,30}\binternship\b|\binternship duration\D{0,8}(\d+)[ -]months?",
                    lower,
                )
            ):
                length = int(span[1] or span[2])
                if not available.internship_months or length > available.internship_months:
                    add(checks, "duration", sentence)
            if re.search(
                r"\b(?:branches|discipline|speciali[sz]ation|majors?)\b.{0,35}\b(?:only|restricted|"
                r"required)\b|\b(?:only|restricted to)\b.{0,40}\b(?:graduates|branches|degree holders)\b",
                lower,
            ):
                add(checks, "branch", sentence)
            if re.search(r"\b(?:no|zero|without) (?:active |standing )?backlogs?\b", lower):
                if profile.education.active_backlogs is None:
                    add(checks, "backlogs", sentence)
                elif profile.education.active_backlogs:
                    add(blocks, "backlogs", sentence)
            if re.search(
                r"\b(?:tier[ -]?(?:1|one|i)|reputed|select)\b.{0,36}\b(?:universit\w+|institut\w+|"
                r"colleges?|schools?)\b|only (?:iit|nit)|\b(?:tier[ -]?(?:1|one|i))\s*$",
                lower,
            ):
                add(checks, "college", sentence)
            if (
                re.search(
                    r"return(?:ing)? to (?:college|university|studies|school)|semester remaining", lower
                )
                and available.returning_to_study is not True
            ):
                add(checks, "return_to_study", sentence)
            if (
                re.search(
                    r"\b(?:noc|no objection certificate|university declaration|college permission)\b", lower
                )
                and available.university_declaration is not True
            ):
                add(checks, "university_permission", sentence)
            if (
                re.search(r"currently (?:enrolled|pursuing)|must be enrolled", lower)
                and profile.education.enrolled is not True
            ):
                add(checks, "enrolment", sentence)
            if re.search(r"\b(?:service (?:agreement|commitment|lock.in)|bond)\b", lower):
                add(checks, "bond", sentence)
            if re.search(r"\b(?:unpaid|without stipend)\b", lower):
                add(blocks if profile.preferences.unpaid_allowed is False else checks, "unpaid", sentence)
            if grade := _GRADE.search(sentence):
                scale = profile.education.scale
                gpa = profile.education.cgpa
                if scale is None or gpa is None or (grade[2] and Decimal(grade[2]) != scale):
                    add(checks, "grade_scale", sentence)
                elif gpa < Decimal(grade[1]):
                    add(blocks, "grade", sentence)
                else:
                    add(positives, "grade", sentence)
            if re.search(
                r"(?:built|hands.on|demonstrated|practical|working knowledge).{0,115}\b(?:llms?|rag|ai is "
                r"a must)\b",
                lower,
            ):
                add(checks, "project_evidence", sentence)
            if re.search(
                r"\b(?:you(?:'ve| have)|demonstrated|previously)\b.{0,85}\b(?:shipped|deployed|prompting|"
                r"production|tinkered)\b|\bmodel you took to production\b",
                lower,
            ):
                add(checks, "project_evidence", sentence)
            if re.search(
                r"(?:create|edit|produce) (?:ai.generated |promotional )?(?:videos|marketing content)", lower
            ):
                add(checks, "creative_duties", sentence)
        if section == "title" or re.search(
            r"^(?:our company|we are a|about us|our clients|our customers)\b", lower
        ):
            continue
        skills_text = sentence
        if discovery and any(r.kind in {"undergraduate", "postgraduate"} for r in reqs):
            # A field of study is not a separate technical proficiency test.
            academic = re.split(
                r"\b(?:with (?:experience|proficiency|skills|knowledge)|"
                r"(?:and|plus) (?:strong |hands.on )?(?:skills|experience|proficiency|"
                r"knowledge|expertise)|must (?:have|know))\b|;",
                sentence,
                maxsplit=1,
                flags=re.I,
            )
            if len(academic) == 1:
                continue
            skills_text = academic[1]
            lower = skills_text.lower()
        hits = match_skills(skills_text, cfg.profile.skills)
        skills = set(hits.matched) | set(hits.gap)
        skills.update(s for s in _MORE_SKILLS if re.search(r"(?<!\w)" + re.escape(s) + r"(?!\w)", lower))
        if discovery:
            for name, pattern in {
                "llm": r"\bllms?\b|\blarge language models?\b",
                "probability": r"\bprobability\b",
                "statistics": r"\bstatistics\b",
                "nlp": r"\bnlp\b",
                "agentic ai": r"\bagentic ai\b",
                "api integration": r"\b(?:api integration|calling models via apis?)\b",
            }.items():
                if re.search(pattern, lower):
                    skills.add(name)
            if not soft and re.search(r"\bdemonstrated\b.{0,75}\bend.to.end projects?\b", lower):
                add(checks, "project_evidence", sentence)
        for token in ("go", "react"):
            if token in skills and re.search(
                r"\b" + token + r" (?:to|beyond|deep|live|through|quickly|fast|out|on|the)\b", lower
            ):
                skills.discard(token)
        used.update(skills)
        if soft:
            optional.update(skills)
        elif skills and (
            section == "required"
            or re.search(r"\b(required|mandatory|must|proficien(?:t|cy)|essential)\b", lower)
        ):
            required.update(skills)
            unknown = skills - profile.confirmed_skills()
            if unknown:
                if re.search(r"\bor\b|/", lower) and skills - unknown:
                    add(checks, "skill_alternatives", sentence)
                elif any(
                    s.state == "absent" and s.review == "confirmed"
                    for k, s in profile.skills.items()
                    if k.casefold() in unknown
                ) and not re.search(r"\bor\b|/", lower):
                    add(blocks, "missing_skill", sentence)
                else:
                    add(checks, "verify_skill", sentence)
    early = any(p.code in {"early_career", "batch"} for p in positives)
    if not early:
        add(checks, "entry_level_unknown", title)
    if not start:
        add(checks, "availability", title)
    if len(jd.split()) < 15 and jd and not raw.description_is_partial:
        add(checks, "short_description", title)
    if blocks:
        status, lane = "ineligible", "exclude"
    elif not jd or raw.description_is_partial:
        status, lane = "insufficient_information", "check" if early else "discovery"
    elif checks:
        status, lane = "needs_verification", "check" if early else "discovery"
    else:
        status, lane = "likely_eligible", "apply"
    return Assessment(
        status,
        lane,
        tuple(blocks),
        tuple(checks),
        tuple(positives),
        tuple(sorted(required)),
        tuple(sorted(optional - required)),
        tuple(sorted(used & profile.confirmed_skills())),
        tuple(requirements),
    )
