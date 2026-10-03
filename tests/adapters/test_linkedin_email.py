"""LinkedIn alert emails (HANDOFF §6, §14 M9): recorded alerts parse to postings, HTML first with a text
fallback, one posting per job id, the email Date as a day-precision date, zero parsed → `warn_zero`, and
fixtures never keep the recipient's name, profile or photo."""

from __future__ import annotations

from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path

import pytest

from tests.adapters.conftest import FIXTURES
from veyra.clock import FixedClock
from veyra.config import VeyraConfig
from veyra.digest.render import health_line
from veyra.models import DatePrecision
from veyra.runner import run_sources
from veyra.sources.base import SourceError, SourceSkipped
from veyra.sources.email_alerts.imap_client import ImapError, parse_email
from veyra.sources.email_alerts.linkedin import (
    LinkedInEmailAdapter,
    cards_from_html,
    cards_from_text,
    parse_salary,
    scrub,
)
from veyra.store.jsonl_store import JobStore

EMAILS = sorted((FIXTURES / "email").glob("linkedin_*.eml"))
NOW = datetime(2026, 10, 3, 9, 0, tzinfo=UTC)


class FakeImap:
    def __init__(self, raws: list[bytes] | Exception):
        self.raws, self.calls = raws, []

    def fetch(self, mailbox, senders, since):
        self.calls.append((mailbox, list(senders), since))
        if isinstance(self.raws, Exception):
            raise self.raws
        return list(self.raws)


def adapter(cfg: VeyraConfig, http, raws, now=NOW) -> LinkedInEmailAdapter:
    return LinkedInEmailAdapter(
        cfg.sources.sources.email_alerts, None, http, FixedClock(now), imap=FakeImap(raws)
    )


def raw(path: Path) -> bytes:
    return path.read_bytes()


def message(
    *, html: str | None = None, text: str = "", date: str = "Sat, 03 Oct 2026 06:56:30 +0000"
) -> bytes:
    msg = EmailMessage()
    msg["From"], msg["Subject"], msg["Date"] = "jobalerts-noreply@linkedin.com", "alert", date
    msg.set_content(text)
    if html is not None:
        msg.add_alternative(html, subtype="html")
    return bytes(msg)


# ── the recordings ────────────────────────────────────────────────────────────


def test_fixtures_present() -> None:
    assert len(EMAILS) == 6


def test_parses_first_recording(cfg, http) -> None:
    postings = list(adapter(cfg, http, [raw(EMAILS[0])]).list_postings())
    assert len(postings) == 8  # 9 cards, Barclays repeated under a second alert
    first = postings[0]
    assert (first.source, first.source_job_id, first.title) == (
        "email:linkedin",
        "4438389604",
        "Data Scientist",
    )
    assert first.company_name == "Infosys" and first.locations_raw == ("Pune Division",)
    assert first.url == "https://www.linkedin.com/jobs/view/4438389604/"
    assert first.description_text is None and first.apply_url is None
    assert first.published_at == datetime(2026, 10, 1, 6, 56, 32, tzinfo=UTC)
    assert first.published_precision == DatePrecision.DAY
    assert first.extra["insights"] == ["2 school alumni"]

    by_id = {p.source_job_id: p for p in postings}
    altraize = by_id["4471997022"]
    assert altraize.extra["workplace"] == "on-site" and altraize.locations_raw == ("Pune Division",)
    assert altraize.salary_raw is not None
    assert (altraize.salary_raw.min, altraize.salary_raw.max) == (3_000_000, 3_500_000)
    assert (altraize.salary_raw.currency, altraize.salary_raw.period) == ("INR", "year")
    assert by_id["4473709693"].extra["workplace"] == "hybrid"
    assert by_id["4473709693"].remote_hint is None


def test_all_recordings_dedupe_across_emails(cfg, http) -> None:
    a = adapter(cfg, http, [raw(p) for p in EMAILS])
    postings = list(a.list_postings())
    ids = [p.source_job_id for p in postings]
    assert len(ids) == len(set(ids)) and len(ids) >= 30 and a.errors == 0
    # a job alerted on Oct 1 and again on Oct 2 keeps the first email's date
    accenture = next(p for p in postings if p.source_job_id == "4448350065")
    assert accenture.published_at is not None and accenture.published_at.day == 1
    assert all(p.title and p.company_name and p.locations_raw for p in postings)


def test_text_fallback_matches_html(cfg, http) -> None:
    for path in EMAILS:
        mail = parse_email(raw(path))
        html = [(c.job_id, c.title, c.company, c.location) for c in cards_from_html(mail.html or "")]
        text = [(c.job_id, c.title, c.company, c.location) for c in cards_from_text(mail.text or "")]
        assert text == html, path.name


def test_text_only_email_uses_fallback(cfg, http) -> None:
    mail = parse_email(raw(EMAILS[0]))
    postings = list(adapter(cfg, http, [message(text=mail.text or "")]).list_postings())
    assert len(postings) == 8 and postings[0].title == "Data Scientist"


# ── failures ──────────────────────────────────────────────────────────────────


def test_unparseable_emails_warn_zero(cfg, http) -> None:
    broken = [message(html="<p>LinkedIn changed the layout</p>", text="nothing here")] * 2
    a = adapter(cfg, http, broken)
    report = run_sources([a], JobStore(), cfg, clock=FixedClock(NOW))
    [health] = report.health
    assert health.status == "warn_zero" and health.retrieved == 0
    assert "parser may be broken" in report.notes["email:linkedin"][-1]
    assert "email:linkedin 0 retrieved (check parser)" in health_line(report.health)


def test_no_emails_is_ok(cfg, http) -> None:
    report = run_sources([adapter(cfg, http, [])], JobStore(), cfg, clock=FixedClock(NOW))
    assert report.health[0].status == "ok"


def test_one_bad_email_is_partial(cfg, http) -> None:
    a = adapter(cfg, http, [message(html="<p>no cards</p>"), raw(EMAILS[0])])
    assert len(list(a.list_postings())) == 8 and a.errors == 1 and not a.zero_yield_suspect


def test_imap_error_is_source_error(cfg, http) -> None:
    with pytest.raises(SourceError, match="login failed"):
        list(adapter(cfg, http, ImapError("login failed for x")).list_postings())


def test_missing_credentials_skip(cfg, http, monkeypatch) -> None:
    monkeypatch.delenv("GMAIL_USER", raising=False)
    monkeypatch.delenv("GMAIL_APP_PASSWORD", raising=False)
    a = LinkedInEmailAdapter(cfg.sources.sources.email_alerts, None, http, FixedClock(NOW))
    with pytest.raises(SourceSkipped):
        list(a.list_postings())


def test_lookback_window(cfg, http) -> None:
    a = adapter(cfg, http, [])
    list(a.list_postings())
    mailbox, senders, since = a._imap.calls[0]  # type: ignore[union-attr]
    assert mailbox == "INBOX" and senders == ["jobalerts-noreply@linkedin.com"]
    assert since.isoformat() == "2026-10-01"


# ── helpers ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("₹3M-₹3.5M / year", (3_000_000, 3_500_000, "year")),
        ("₹40K/month", (40_000, 40_000, "month")),
        ("₹6L – ₹9L / yr", (600_000, 900_000, "year")),
        ("₹1,200/hr", (1_200, 1_200, "hour")),
    ],
)
def test_parse_salary(line, expected) -> None:
    s = parse_salary(("Actively recruiting", line))
    assert s is not None and (s.min, s.max, s.period) == expected


def test_parse_salary_absent() -> None:
    assert parse_salary(("Easy Apply", "$120K/yr")) is None


def test_scrub_blanks_recipient() -> None:
    html = (
        '<a href="https://in.linkedin.com/comm/in/janedoe42?trk=x">'
        '<img src="https://media.licdn.com/dms/image/v2/X/profile-displayphoto-scale_200_200/B/0/1" alt="Jane Doe">'
        "</a><td> This email was intended for Jane Doe (Student @XYZ | CSE (AI&amp;ML) ) </td>"
        '<a href="https://www.linkedin.com/comm/jobs/view/123/?trackingId=abc">job</a> me@gmail.com'
    )
    out = scrub(html, ["me@gmail.com"])
    for leak in ("Jane", "Doe", "janedoe42", "displayphoto", "XYZ", "trackingId", "me@gmail.com"):
        assert leak not in out
    assert "/jobs/view/123/" in out and "intended for Alex Example" in out


def test_fixtures_hold_no_personal_data() -> None:
    for path in EMAILS:
        mail = parse_email(raw(path))
        blob = f"{mail.subject}\n{mail.text}\n{mail.html}"
        assert "intended for Alex Example" in blob, path.name
        assert "displayphoto" not in blob and "@gmail.com" not in blob
        assert "/in/redacted" in blob or "/in/" not in blob
