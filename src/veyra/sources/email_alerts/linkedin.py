"""LinkedIn job-alert emails (HANDOFF §6 "Email alerts: LinkedIn", M9). `completeness = STREAM`.

Never fetches LinkedIn pages (§15 rule 5): everything comes from the alert email itself.

Verified against recorded alerts (tests/fixtures/email/, Oct 2026):
- HTML job cards are `<a href=".../jobs/view/<id>/...">` whose text lines are: title, "Company · Location",
  then optional insights ("Actively recruiting", "2 school alumni", "₹3M-₹3.5M / year", "Easy Apply").
  The location may end in "(Hybrid)" / "(On-site)" / "(Remote)". The same id is also on bare logo and
  title-only anchors: only an anchor whose second line contains " · " is a card.
- The plain-text part has the same cards (title / company / location / insights / "View job: <url>") without
  work mode or salary: the fallback when the HTML yields nothing.
- One email carries several alerts ("New jobs from your other alerts"), and a job repeats across alerts and
  emails → yielded once, dated by the first (oldest) email.
- The footer names the recipient ("This email was intended for <name> (<headline>)") and links their profile
  and photo: `record()` blanks all of it before a fixture is written.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from email.message import EmailMessage
from pathlib import Path

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from veyra.config.models import EmailAlertsCfg
from veyra.http import HttpClient
from veyra.models import Completeness, DatePrecision, RawPosting, SalaryRaw
from veyra.sources.base import ProbeRequest, SourceAdapter, SourceError, SourceSkipped
from veyra.sources.email_alerts.imap_client import AlertEmail, ImapClient, ImapError, parse_email

JOB_URL = "https://www.linkedin.com/jobs/view/{id}/"

_URL = re.compile(r"https?://[^\s\"'<>)]+")
_RECIPIENT = re.compile(r"intended for\s+([^(<\n]+?)\s*\(", re.IGNORECASE)
_INTENDED = re.compile(r"(intended for)\s+[^<\n]*", re.IGNORECASE)
_PROFILE = re.compile(r"(linkedin\.com/(?:comm/)?in/)[^/\s\"'<>?#]+", re.IGNORECASE)
_PHOTO = re.compile(r"https://media\.licdn\.com/[^\s\"'<>]*profile-displayphoto[^\s\"'<>]*")

_JOB_ID = re.compile(r"/jobs/view/(\d+)")
_VIEW_JOB = re.compile(r"View job:\s*\S*/jobs/view/(\d+)\S*")
_WORKPLACE = re.compile(r"\s*\((remote|hybrid|on-site)\)\s*$", re.IGNORECASE)
_TEXT_NOISE = re.compile(r"https?://|^<|^-{3,}|^your job alert|^new jobs", re.IGNORECASE)
_AMOUNT = r"₹\s*([\d.,]+)\s*([KLM]?)"
_SALARY = re.compile(
    rf"{_AMOUNT}(?:\s*[-–]\s*{_AMOUNT})?\s*/\s*(year|yr|month|mo|day|hour|hr)\b", re.IGNORECASE
)
_MULTIPLIER = {"": 1.0, "K": 1e3, "L": 1e5, "M": 1e6}  # L = lakh
_PERIOD = {"yr": "year", "mo": "month", "hr": "hour"}  # abbreviations; full words map to themselves


def scrub(text: str, secrets: list[str]) -> str:
    """For fixtures: drop every URL's query string and fragment (tracking tokens); blank the recipient's
    name, headline, profile link and photo, and any other personal strings."""
    names = {m.group(1).strip() for m in _RECIPIENT.finditer(text)}
    text = _INTENDED.sub(r"\1 Alex Example", text)
    text = _PHOTO.sub("https://media.licdn.com/redacted.jpg", text)
    text = _URL.sub(lambda m: m.group(0).split("?", 1)[0].split("#", 1)[0], text)
    text = _PROFILE.sub(r"\1redacted", text)
    for s in secrets:
        if s:
            text = re.sub(re.escape(s), "alerts@example.com", text, flags=re.IGNORECASE)
    for name in names:
        text = re.sub(re.escape(name), "Alex Example", text, flags=re.IGNORECASE)
    return text


@dataclass(frozen=True)
class Card:
    job_id: str
    title: str
    company: str | None
    location: str | None
    workplace: str | None  # remote | hybrid | on-site; HTML only
    insights: tuple[str, ...]


def _split_location(text: str) -> tuple[str | None, str | None]:
    m = _WORKPLACE.search(text)
    loc = text[: m.start()] if m else text
    return loc.strip() or None, m.group(1).lower() if m else None


def cards_from_html(html: str) -> list[Card]:
    cards = []
    for a in HTMLParser(html).css("a[href]"):
        m = _JOB_ID.search(a.attributes.get("href") or "")
        if not m:
            continue
        lines = [s.strip() for s in a.text(separator="\n").split("\n") if s.strip()]
        if len(lines) < 2 or " · " not in lines[1]:
            continue  # the card's logo or title-only anchor
        company, _, rest = lines[1].partition(" · ")
        location, workplace = _split_location(rest)
        insights = tuple(lines[2:])
        cards.append(Card(m.group(1), lines[0], company.strip() or None, location, workplace, insights))
    return cards


def cards_from_text(text: str) -> list[Card]:
    """A card is the first paragraph with ≥3 non-noise lines before its "View job:" line."""
    cards, start = [], 0
    for m in _VIEW_JOB.finditer(text):
        chunk, start = text[start : m.start()], m.end()
        paragraphs = [
            [s for s in (ln.strip() for ln in para.splitlines()) if s and not _TEXT_NOISE.search(s)]
            for para in re.split(r"\n\s*\n", chunk)
        ]
        i = next((i for i, para in enumerate(paragraphs) if len(para) >= 3), None)
        if i is None:
            continue
        title, company, location, *more = paragraphs[i]
        insights = [*more, *(s for para in paragraphs[i + 1 :] for s in para)]
        cards.append(Card(m.group(1), title, company, location, None, tuple(insights)))
    return cards


def parse_alert(mail: AlertEmail) -> list[Card]:
    """The cards of one alert email, HTML first with a plain-text fallback; each job id once."""
    cards = cards_from_html(mail.html) if mail.html else []
    if not cards and mail.text:
        cards = cards_from_text(mail.text)
    seen: set[str] = set()
    return [c for c in cards if not (c.job_id in seen or seen.add(c.job_id))]


def parse_salary(insights: tuple[str, ...]) -> SalaryRaw | None:
    """The alert card's stated pay: "₹3M-₹3.5M / year", "₹40K/month" (K/L/M = thousand/lakh/million)."""
    for line in insights:
        m = _SALARY.search(line)
        if not m:
            continue
        lo = float(m.group(1).replace(",", "")) * _MULTIPLIER[m.group(2).upper()]
        hi = float(m.group(3).replace(",", "")) * _MULTIPLIER[m.group(4).upper()] if m.group(3) else lo
        unit = m.group(5).lower()
        return SalaryRaw(min=lo, max=hi, currency="INR", period=_PERIOD.get(unit, unit),  # type: ignore[arg-type]
                         is_estimated=False, source_field="linkedin.alert_card")  # fmt: skip
    return None


class LinkedInEmailAdapter(SourceAdapter):
    kind = "email"
    completeness = Completeness.STREAM

    def __init__(
        self, cfg: EmailAlertsCfg, company, http: HttpClient, clock, *, imap: ImapClient | None = None
    ):
        super().__init__(cfg, company, http, clock)
        self._imap = imap

    @property
    def name(self) -> str:
        return "email:linkedin"

    @property
    def senders(self) -> list[str]:
        return list(self.cfg.parsers["linkedin"].senders)  # type: ignore[attr-defined]

    def imap(self) -> ImapClient:
        if self._imap is not None:
            return self._imap
        user, password = (
            os.environ.get("GMAIL_USER", "").strip(),
            os.environ.get("GMAIL_APP_PASSWORD", "").strip(),
        )
        if not user or not password:
            raise SourceSkipped("no GMAIL_USER / GMAIL_APP_PASSWORD")
        self._imap = ImapClient(self.cfg.imap_host, user, password.replace(" ", ""))  # type: ignore[attr-defined]
        return self._imap

    def fetch_raw(self) -> list[bytes]:
        cfg: EmailAlertsCfg = self.cfg  # type: ignore[assignment]
        since = (self.clock.now() - timedelta(days=cfg.lookback_days)).date()
        try:
            return self.imap().fetch(cfg.mailbox, self.senders, since)
        except ImapError as e:
            raise SourceError(str(e)) from None

    def probe_requests(self) -> list[ProbeRequest]:
        return []  # IMAP, not HTTP: see record()

    def record(self, out_dir: Path) -> list[Path]:
        """Save each matching email as a scrubbed, minimal .eml (From/Subject/Date + text and HTML bodies)."""
        out_dir.mkdir(parents=True, exist_ok=True)
        personal = [os.environ.get("GMAIL_USER", "")]
        paths = []
        for i, raw in enumerate(self.fetch_raw(), 1):
            mail = parse_email(raw)
            msg = EmailMessage()
            msg["From"], msg["Subject"] = mail.sender, scrub(mail.subject, personal)
            if mail.sent_at:
                msg["Date"] = mail.sent_at.strftime("%a, %d %b %Y %H:%M:%S +0000")
            msg.set_content(scrub(mail.text or "", personal))
            if mail.html:
                msg.add_alternative(scrub(mail.html, personal), subtype="html")
            stamp = f"{mail.sent_at:%Y%m%d}" if mail.sent_at else "nodate"
            path = out_dir / f"linkedin_{stamp}_{i:02d}.eml"
            path.write_bytes(bytes(msg))
            paths.append(path)
        return paths

    def list_postings(self) -> Iterator[RawPosting]:
        now = self.clock.now()
        raws = self.fetch_raw()
        seen: set[str] = set()
        for n, raw in enumerate(raws, 1):
            try:
                mail = parse_email(raw)
                cards = parse_alert(mail)
            except Exception as e:  # one unreadable email must not hide the others
                self.skip(f"email {n}", e)
                continue
            if not cards:
                self.skip(f"email {n} ({mail.subject[:60]!r})", ValueError("no job cards found"))
                continue
            for card in cards:
                if card.job_id in seen:
                    continue
                seen.add(card.job_id)
                yield self._posting(card, mail, now)
        if raws and not seen:
            self.zero_yield_suspect = True
            self.notes.append(f"{len(raws)} alert email(s) but 0 jobs parsed: parser may be broken")

    def _posting(self, card: Card, mail: AlertEmail, now) -> RawPosting:
        return RawPosting(
            source=self.name,
            source_job_id=card.job_id,
            title=card.title,
            company_name=card.company,
            company_id=None,  # resolved from the name via company aliases
            locations_raw=(card.location,) if card.location else (),
            url=JOB_URL.format(id=card.job_id),
            apply_url=None,
            description_text=None,
            description_is_partial=False,
            published_at=mail.sent_at,
            published_precision=DatePrecision.DAY if mail.sent_at else DatePrecision.UNKNOWN,
            posted_relative_text=None,
            salary_raw=parse_salary(card.insights),
            employment_type=None,
            remote_hint="remote" if card.workplace == "remote" else None,
            requisition_id=None,
            retrieved_at=now,
            extra={"workplace": card.workplace, "insights": list(card.insights)},
        )
