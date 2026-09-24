"""Workday relative dates, ISO/epoch dates, deadlines, company aliases, URL canonicalisation, req ids
(HANDOFF §13)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from veyra.config import VeyraConfig
from veyra.models import DatePrecision
from veyra.normalize.company import CompanyIndex
from veyra.normalize.dates import age_hours, from_epoch_ms, parse_deadline, parse_iso, parse_workday_posted
from veyra.normalize.urls import canonical_url, normalize_req_id

NOW = datetime(2026, 9, 24, 1, 47, tzinfo=UTC)

# ---------------------------------------------------------------- dates


@pytest.mark.parametrize(
    ("text", "days", "open_ended"),
    [
        ("Posted Today", 0, False),
        ("Posted Yesterday", 1, False),
        ("Posted 1 Day Ago", 1, False),
        ("Posted 3 Days Ago", 3, False),
        ("Posted 30+ Days Ago", 30, True),
        ("30+ Days Ago", 30, True),
        ("posted today", 0, False),
    ],
)
def test_workday_relative(text: str, days: int, open_ended: bool) -> None:
    d = parse_workday_posted(text, NOW)
    assert d.at == NOW - timedelta(days=days)
    assert d.precision == DatePrecision.RELATIVE
    assert d.open_ended is open_ended


def test_workday_30_plus_is_stale_age() -> None:
    """Golden case 24: '30+ Days Ago' → age ≥ 30d, beyond the 168h LOW window → STALE downstream."""
    d = parse_workday_posted("Posted 30+ Days Ago", NOW)
    assert age_hours(d.at, NOW) == 30 * 24 > 168


@pytest.mark.parametrize("text", [None, "", "Posted recently", "2 Locations"])
def test_workday_unknown(text: str | None) -> None:
    d = parse_workday_posted(text, NOW)
    assert (d.at, d.precision) == (None, DatePrecision.UNKNOWN)


def test_parse_iso() -> None:
    exact = parse_iso("2026-09-23T18:30:00Z")
    assert (exact.at, exact.precision) == (datetime(2026, 9, 23, 18, 30, tzinfo=UTC), DatePrecision.EXACT)
    offset = parse_iso("2026-09-24T07:17:00+05:30")
    assert offset.at == datetime(2026, 9, 24, 1, 47, tzinfo=UTC)
    naive = parse_iso("2026-09-23T10:00:00")
    assert naive.at is not None and naive.at.tzinfo == UTC
    day = parse_iso("2026-09-20")
    assert (day.at, day.precision) == (datetime(2026, 9, 20, tzinfo=UTC), DatePrecision.DAY)
    assert parse_iso("not a date").precision == DatePrecision.UNKNOWN
    assert parse_iso(None).at is None


def test_from_epoch_ms() -> None:
    d = from_epoch_ms(1_790_000_000_000)
    assert d.precision == DatePrecision.EXACT
    assert d.at == datetime.fromtimestamp(1_790_000_000, UTC)
    assert from_epoch_ms(None).precision == DatePrecision.UNKNOWN


def test_age_hours() -> None:
    assert age_hours(NOW - timedelta(hours=8), NOW) == 8
    assert age_hours(None, NOW) is None


@pytest.mark.parametrize(
    ("text", "deadline"),
    [
        ("Apply by 30 Sep 2026.", date(2026, 9, 30)),
        ("Last date to apply: 27/09/2026", date(2026, 9, 27)),
        ("Application deadline: September 28, 2026", date(2026, 9, 28)),
        ("Applications close on 2026-10-01", date(2026, 10, 1)),
        ("Deadline - 1st October 2026", date(2026, 10, 1)),
        ("Apply today! We review applications on a rolling basis.", None),
        (None, None),
    ],
)
def test_parse_deadline(text: str | None, deadline: date | None) -> None:
    assert parse_deadline(text) == deadline


# ---------------------------------------------------------------- company aliases


@pytest.mark.parametrize(
    ("name", "company_id"),
    [
        ("Red Hat", "redhat"),
        ("Red Hat India Pvt. Ltd.", "redhat"),
        ("RedHat", "redhat"),
        ("Citicorp Services India Private Limited", "citi"),
        ("Citibank N.A.", "citi"),
        ("Mastercard India Services", "mastercard"),
        ("Deutsche India Pvt. Ltd.", "deutsche-bank"),
        ("Deutsche Bank", "deutsche-bank"),
        ("PubMatic India Pvt Ltd", "pubmatic"),
        ("Cybage Software Pvt. Ltd.", "cybage"),
        ("VMware", "broadcom"),
        ("ZS Associates", "zs"),
        ("Dassault Systèmes", "dassault-systemes"),
        ("Tata Consultancy Services", "tcs"),
        ("BNY Mellon", "bny"),
        ("Some Startup Pvt Ltd", None),
        ("", None),
        (None, None),
    ],
)
def test_company_resolve(name: str | None, company_id: str | None, cfg: VeyraConfig) -> None:
    assert CompanyIndex(cfg.sources.companies).resolve(name) == company_id


def test_company_display(cfg: VeyraConfig) -> None:
    idx = CompanyIndex(cfg.sources.companies)
    assert idx.display("redhat") == "Red Hat"
    assert idx.display(None, "Acme Labs ") == "Acme Labs"
    assert idx.display(None) == "Unknown company"


# ---------------------------------------------------------------- URLs and requisition ids


@pytest.mark.parametrize(
    ("url", "canonical"),
    [
        # Workday: locale segment and /apply suffix removed
        (
            "https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/India-Pune/System-Software-Engineer_JR2015112",
            "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/India-Pune/System-Software-Engineer_JR2015112",
        ),
        (
            "https://redhat.wd5.myworkdayjobs.com/jobs/job/Pune/Trainee---Associate-Software-Engineer_R-050060/apply/autofillWithResume",
            "https://redhat.wd5.myworkdayjobs.com/jobs/job/Pune/Trainee---Associate-Software-Engineer_R-050060",
        ),
        # tracking params dropped, gh_jid kept, fragment dropped, host lowercased, trailing slash stripped
        (
            "HTTPS://Boards.Greenhouse.io/pubmatic/jobs/123/?utm_source=x&gh_src=abc&gh_jid=123#apply",
            "https://boards.greenhouse.io/pubmatic/jobs/123?gh_jid=123",
        ),
        (
            "https://careers.example.com/job/42?src=linkedin&refId=9&trackingId=7&lang=en&source=feed&iis=a&iisn=b&codes=c",
            "https://careers.example.com/job/42",
        ),
        ("https://jobs.lever.co/mindtickle/abc-123/", "https://jobs.lever.co/mindtickle/abc-123"),
        # remaining params sorted for stability
        ("https://x.com/j?b=2&a=1", "https://x.com/j?a=1&b=2"),
        # LinkedIn: /jobs/view/<id>, tracking stripped
        (
            "https://www.linkedin.com/jobs/view/4012345678/?refId=abc&trackingId=xyz",
            "https://www.linkedin.com/jobs/view/4012345678",
        ),
        (
            "https://in.linkedin.com/jobs/view/software-engineer-at-acme-4012345678?trk=public",
            "https://www.linkedin.com/jobs/view/4012345678",
        ),
        (
            "https://www.linkedin.com/comm/jobs/view/4012345678/?trackingId=1",
            "https://www.linkedin.com/jobs/view/4012345678",
        ),
    ],
)
def test_canonical_url(url: str, canonical: str) -> None:
    assert canonical_url(url) == canonical


def test_canonical_url_is_idempotent() -> None:
    url = "https://redhat.wd5.myworkdayjobs.com/en-US/jobs/job/Pune/X_R-1/apply?utm_medium=e"
    assert canonical_url(canonical_url(url)) == canonical_url(url)


@pytest.mark.parametrize(
    ("req", "workday", "expected"),
    [
        ("R-052002-2", True, "R-052002"),  # Workday re-post suffix stripped
        ("r-052002-12", True, "R-052002"),
        ("R-050060", True, "R-050060"),  # the id itself is not a suffix
        ("JR2015112", True, "JR2015112"),
        ("REQ-12", True, "REQ-12"),
        ("R-052002-2", False, "R-052002-2"),  # only Workday re-posts are collapsed
        (" 12345 ", False, "12345"),
        ("", False, None),
        (None, True, None),
    ],
)
def test_normalize_req_id(req: str | None, workday: bool, expected: str | None) -> None:
    assert normalize_req_id(req, workday=workday) == expected
