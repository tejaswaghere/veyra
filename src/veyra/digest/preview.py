"""A private, transport-independent preview. Does not contact Telegram."""

import csv
import io
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from veyra.digest.render import MAX_MESSAGE_CHARS, esc

HOSTS = {
    "jobs.lever.co",
    "jobs.ashbyhq.com",
    "job-boards.greenhouse.io",
    "job-boards.eu.greenhouse.io",
    "boards.greenhouse.io",
    "pubmatic.com",
    "www.druva.com",
    "www.observe.ai",
}


def link(url):
    try:
        u = urlsplit(url)
        if (
            len(url) <= 400
            and not re.search(r"[\x00-\x1f\x7f]", url)
            and u.scheme == "https"
            and u.netloc in HOSTS
            and "\\" not in url
            and not re.search(r"\s", url)
        ):
            return url
    except ValueError:
        pass
    return ""


IST = ZoneInfo("Asia/Kolkata")
LABELS = {"apply": "Apply first", "check": "Check first", "discovery": "Explore", "exclude": "Excluded"}
CHECKS = {
    "project_evidence": "Verify hands-on project evidence",
    "project_path": "Check which project examples qualify",
    "verify_skill": "Confirm the required skills",
    "college": "Check the college restriction",
    "grade": "Grade below the stated cutoff",
    "professional": "Check required work experience",
    "entry_level_unknown": "Fresher eligibility unclear",
    "missing_description": "Full description missing",
    "partial_description": "Partial description",
    "prior_internship": "Check the prior internship requirement",
    "undergraduate": "Check degree requirements",
    "technical_scope": "Check the technical responsibilities",
    "skill_alternatives": "Check acceptable skill combinations",
    "enrolment": "Confirm enrolment",
    "availability": "Check the start date",
    "start": "Check the start date",
    "stipend": "Confirm monthly pay against your preference",
    "stipend_unknown": "Monthly stipend unclear",
    "onsite": "Check onsite availability",
    "full_time_internship": "Check full-time availability",
}


def clean(value):
    return " ".join(re.sub(r"[\u202a-\u202e\u2066-\u2069\x00-\x08\x0b-\x1f]", " ", str(value)).split())


def clip(value, n):
    text = clean(value)
    return text[: n - 1] + "…" if len(text) > n else text


@dataclass(frozen=True)
class Card:
    job: str
    company: str
    title: str
    lane: str
    location: str
    terms: str
    reason: str
    concerns: tuple[str, ...]
    url: str
    source: str
    age: str
    group: str


def card(row, now: datetime):
    job = row["normalized"]
    raw = job.raw
    rec = row["record"]
    a = row["assessment"]
    p = row["priority"]
    salary = rec.last_eval.get("salary_display")
    terms = ["Internship" if job.is_internship else (raw.employment_type or "Role").replace("_", " ")]
    jd = raw.description_text or ""
    workplace = raw.extra.get("workplace_type") or raw.remote_hint
    if workplace:
        terms.append(str(workplace))
    elif re.search(r"\b(?:onsite|on-site|in-office)\b", jd, re.I):
        terms.append("Onsite mentioned")
    if job.is_internship and (
        span := re.search(r"\b(\d{1,2})[- ]months?\b[^.\n]{0,50}\binternship\b", jd, re.I)
    ):
        terms.append(span[1] + " months")
    if salary:
        terms.append(salary)
    elif job.is_internship and re.search(r"\bstipend\b", jd, re.I):
        terms.append("Stipend mentioned")
    years = job.batch_years
    if years:
        terms.append("Batch " + ", ".join(map(str, years)))
    if job.has_ppo:
        terms.append("PPO mentioned")
    source = raw.source
    age = "Posting date unknown"
    if raw.published_at and raw.published_at <= now:
        age = "Posted " + raw.published_at.astimezone(IST).strftime("%d %b %Y")
    deadline = p.deadline or rec.last_eval.get("evidence", {}).get("deadline")
    if deadline:
        age = "Deadline " + deadline
    signals = [clean(p.evidence) if p.evidence != raw.title else p.domain]
    if p.matches:
        signals.append("Skills in common · " + ", ".join(p.matches[:5]))
    flags = {f.code for f in a.checks}
    warnings = [CHECKS.get(f.code, f.code.replace("_", " ").capitalize()) for f in (*a.blockers, *a.checks)]
    if "project_evidence" in flags and "project_path" in flags:
        warnings.remove(CHECKS["project_path"])
    if not row["url"]:
        warnings.append("No verified link")
    return Card(
        rec.veyra_id,
        clean(job.company_display),
        clean(raw.title),
        p.lane,
        clean(" / ".join(raw.locations_raw)) or "Location unclear",
        clean(" · ".join(terms)),
        " · ".join(signals),
        tuple(dict.fromkeys([*p.cautions, *warnings])),
        link(row["url"]),
        source,
        age,
        rec.probable_duplicate_of or rec.veyra_id,
    )


@dataclass(frozen=True)
class Part:
    kind: str
    body: bytes
    # Only jobs visibly included in the message count toward notification history.
    visible: tuple[tuple[str, str, str], ...] = ()


def safe_cell(value):
    value = clean(value)
    return "'" + value if value.lstrip("\ufeff ").startswith(("=", "+", "-", "@")) else value


def attachment(cards):
    buf = io.StringIO(newline="")
    w = csv.writer(buf)
    w.writerow(
        ["id", "priority", "company", "role", "location", "terms", "date", "why", "checks", "source", "url"]
    )
    for c in cards:
        if c.lane == "exclude":
            continue
        w.writerow(
            [
                safe_cell(s)
                for s in (
                    c.job,
                    LABELS[c.lane],
                    c.company,
                    c.title,
                    c.location,
                    c.terms,
                    c.age,
                    c.reason,
                    " · ".join(c.concerns),
                    c.source,
                    c.url,
                )
            ]
        )
    return Part("csv", buf.getvalue().encode("utf-8-sig"))


def _entry(c, n):
    def short(text, size):
        return esc(clip(text, size))

    lines = [
        f"<b>{n}. {short(c.company, 55)} · {short(c.title, 75)}</b>",
        f"{short(c.location, 65)} · {short(c.terms, 100)} · {short(c.age, 32)}",
        "Fit · " + short(c.reason, 165),
    ]
    if c.concerns:
        lines.append("Check · " + short(" · ".join(c.concerns[:2]), 105))
    if link(c.url):
        lines.append(f'<a href="{esc(c.url)}">Employer listing</a>')
    lines.append(f"<code>{esc(c.job)}</code>")
    return "\n".join(lines)


def units(text):
    return len(text.encode("utf-16-le")) // 2


def pack(selected, *, now: datetime, total: int, boards: int, limit: int = MAX_MESSAGE_CHARS):
    header = (
        f"<b>VEYRA · MORNING BRIEF</b>    {now.astimezone(IST):%d %b %Y}\n"
        f"{total} India signals · {boards} boards observed\n"
        f"{sum(c.lane == 'apply' for c in selected)} apply first · "
        f"{sum(c.lane == 'check' for c in selected)} check first"
    )
    if not selected:
        header += "\nNo new actionable matches in this snapshot."
    if units(header) > limit:
        raise ValueError("Message limit too small")
    parts = []
    body = header
    visible = []
    previous = None
    for n, c in enumerate(selected, 1):
        if not re.fullmatch(r"vy_[a-zA-Z0-9_-]{1,64}", c.job) or c.lane not in {"apply", "check"}:
            raise ValueError("Unexpected job or lane")
        entry = _entry(c, n)
        heading = f"<b>{LABELS[c.lane]}</b>\n"
        block = (heading if previous != c.lane else "") + entry
        if units(body + "\n\n" + block) > limit:
            parts.append(Part("message", body.encode(), tuple(visible)))
            visible = []
            body = heading + entry
            if units(body) > limit:
                body = heading + f"{n}. {esc(clip(c.title, 35))} · <code>{esc(c.job)}</code>"
                if units(body) > limit:
                    raise ValueError("Message limit too small")
        else:
            body += "\n\n" + block
        visible.append((c.job, c.group, c.lane))
        previous = c.lane
    parts.append(Part("message", body.encode(), tuple(visible)))
    return parts
