"""Offline ordering. Evidence and user interest never erase eligibility findings."""

import re
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from veyra.candidate import CandidateProfile
from veyra.evaluate.requirements import sections
from veyra.evaluate.shadow import Assessment
from veyra.models import NormalizedJob
from veyra.normalize.dates import parse_deadline

_AI = re.compile(
    r"\b(ai|ml|mlops|nlp|genai|llms?|rag|machine learning|deep learning|data scien\w+|"
    r"computer vision|language models?|voice agents?|retrieval pipelines?|fine.tun\w*)\b",
    re.I,
)
_BUILD = re.compile(
    r"\b(build|design|train|develop|deploy|evaluate|experiment|implement|prototype|"
    r"optimi[sz]e|write|ship|test|fine.tun|debug)\w*\b",
    re.I,
)
_DEV = re.compile(r"\b(sde|software|backend|full.stack|developer|platform|data engineer|python)\b", re.I)
_SPECIALIST = re.compile(
    r"\b(cybersecurity|security|sales|people operations|customer support|"
    r"technical support|customer experience|mobile|front.end|frontend)\b",
    re.I,
)


@dataclass(frozen=True)
class Priority:
    lane: str
    domain: str
    evidence: str
    cautions: tuple[str, ...]
    matches: tuple[str, ...]
    deadline: str
    key: tuple


def ai_duty(sentence: str) -> bool:
    text = sentence.strip(" -•0123456789.").lower()
    if not _AI.search(text) or not _BUILD.search(text):
        return False
    # Distinguish building an AI feature from company boilerplate and use of coding assistants.
    if re.search(r"^you build with ai (?:agents|tools)|\b(?:copilot|cursor) (?:daily|every day)", text):
        return False
    return bool(
        _BUILD.match(text)
        or re.match(
            r"(?:you(?:'ll| will|’ll)?|your (?:role|work)|as (?:a|an) |.{1,32}: ).{0,70}"
            r"\b(?:build|develop|design|train|deploy|experiment|implement|evaluate|ship|test)\w*\b",
            text,
        )
    )


def priority(job: NormalizedJob, a: Assessment, profile: CandidateProfile, *, now: datetime) -> Priority:
    r = job.raw
    jd = r.description_text or ""
    duties = next((s for s, part in sections(jd) if part == "body" and ai_duty(s)), "")
    primary = bool(_AI.search(r.title) or duties)
    domain = "AI / data" if primary else "Software" if _DEV.search(r.title) else "Other"
    flags = {f.code for f in a.checks}
    cautions = []
    if "college" in flags:
        cautions.append("College restriction")
    if re.search(r"c\+\+", r.title, re.I) or set(a.required) == {"c++"}:
        cautions.append("C++ focus")
    if _SPECIALIST.search(r.title):
        cautions.append("Specialist work outside preferred focus")
    if flags & {"professional", "internship", "skill_tenure"}:
        cautions.append("Experience minimum unresolved")
    if flags & {"grade_scale", "graduation_window", "batch_exception", "immediate", "duration", "branch"}:
        cautions.append("Academic or timing condition")
    if "creative_duties" in flags:
        cautions.append("Creative production duties")
    lane = a.lane
    if lane in {"check", "apply"} and (cautions or domain == "Other"):
        lane = "discovery"
    complete = bool(jd and not r.description_is_partial)
    if lane == "apply" and (
        a.checks or not complete or not {x.code for x in a.positives} & {"batch", "early_career"}
    ):
        lane = "check"
    if a.blockers:
        lane = "exclude"
    confirmed = profile.confirmed_skills()
    required = set(a.required)
    projects = {
        t.casefold()
        for p in profile.projects.values()
        if p.status == "completed" and p.review == "confirmed"
        for c in p.contributions.values()
        if c.review == "confirmed"
        for t in c.technologies
    }
    location = " ".join(r.locations_raw).casefold().replace("bangalore", "bengaluru")
    places = profile.preferences.locations
    loc = next((n for n, x in enumerate(places) if x.casefold() in location), len(places))
    deadline = parse_deadline(jd)
    if deadline and deadline < now.astimezone(ZoneInfo("Asia/Kolkata")).date():
        lane = "exclude"
    ppo = bool(re.search(r"\bppo\b|pre.placement offer|potential for full.time conversion", jd, re.I))
    key = (
        {"apply": 0, "check": 1, "discovery": 2, "exclude": 3}[lane],
        bool(cautions),
        {"AI / data": 0, "Software": 1, "Other": 2}[domain],
        not complete,
        not job.is_internship,
        not bool(_AI.search(r.title)),
        not bool(duties),
        len(required - confirmed),
        -len(required & confirmed),
        -len(projects & (required | set(a.confirmed))),
        -len(set(a.optional) & confirmed),
        loc,
        not ppo,
        deadline.isoformat() if deadline else "9999-12-31",
        -(r.published_at or r.retrieved_at).timestamp(),
        r.source,
        r.source_job_id,
    )
    return Priority(
        lane,
        domain,
        duties or r.title,
        tuple(cautions),
        a.confirmed,
        deadline.isoformat() if deadline else "",
        key,
    )


def shortlist(ranked):
    """Only use eligible or actionable review slots. Do not backfill with discovery."""
    selected = []
    seen = set()
    checks = 0
    for row in ranked:
        lane = row["priority"].lane
        rec = row["record"]
        root = rec.probable_duplicate_of or rec.veyra_id
        if root in seen or rec.status != "open" or rec.notified_at is not None:
            continue
        if lane not in ("apply", "check") or (lane == "check" and checks >= 2):
            continue
        selected.append(row)
        seen.add(root)
        checks += lane == "check"
        if len(selected) == 10:
            break
    return selected
