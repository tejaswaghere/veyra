"""Ashby public job board API (startups: Sarvam, many YC companies). `completeness = FULL`.

Verified against a recorded fixture (tests/fixtures/ashby/, Oct 2026):
- envelope `{"jobs": [...], "apiVersion": "1"}`; only listed jobs are returned (`isListed` is always true).
- `descriptionPlain` is the full JD as text; `publishedAt` is ISO 8601 → exact date.
- `location` is a short name ("Bengaluru"); `address.postalAddress` adds region + country, so
  "Locality, Region, Country" is built when present. `secondaryLocations[]` has the same shape.
- `employmentType` is FullTime | PartTime | Intern | Contract | Temporary.
- `compensation.summaryComponents[]` (with `includeCompensation=true`) is mapped per Ashby's documented
  shape `{compensationType: "Salary", interval: "1 YEAR", currencyCode, minValue, maxValue}`; the
  recording has none.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from veyra.models import Completeness, RawPosting, SalaryRaw
from veyra.normalize.dates import parse_iso
from veyra.sources.base import ProbeRequest, SourceAdapter, SourceError

API = "https://api.ashbyhq.com/posting-api/job-board/{org}"
PARAMS = {"includeCompensation": "true"}
_EMPLOYMENT = {"FullTime": "full_time", "Intern": "intern", "Contract": "contract", "Temporary": "contract"}
_INTERVALS = {"1 YEAR": "year", "1 MONTH": "month", "1 DAY": "day", "1 HOUR": "hour"}


def _place(name: str | None, address: Any) -> str | None:
    postal = (address.get("postalAddress") if isinstance(address, dict) else None) or {}
    parts = [postal.get(k) for k in ("addressLocality", "addressRegion", "addressCountry")]
    full = ", ".join(dict.fromkeys(p.strip() for p in parts if isinstance(p, str) and p.strip()))
    name = (name or "").strip()
    if full and name and name.lower() not in full.lower():
        return f"{name}, {full}"
    return full or name or None


def _locations(job: dict[str, Any]) -> tuple[str, ...]:
    places = [_place(job.get("location"), job.get("address"))]
    places += [_place(s.get("location"), s.get("address")) for s in job.get("secondaryLocations") or ()]
    return tuple(dict.fromkeys(p for p in places if p))


def _salary(job: dict[str, Any]) -> SalaryRaw | None:
    comp = job.get("compensation") or {}
    for c in comp.get("summaryComponents") or ():
        if c.get("compensationType") != "Salary" or (c.get("minValue") is None and c.get("maxValue") is None):
            continue
        return SalaryRaw(
            min=float(c["minValue"]) if c.get("minValue") is not None else None,
            max=float(c["maxValue"]) if c.get("maxValue") is not None else None,
            currency=c.get("currencyCode"),
            period=_INTERVALS.get(c.get("interval") or ""),  # type: ignore[arg-type]
            is_estimated=False,
            source_field="ashby.compensation",
        )
    return None


class AshbyAdapter(SourceAdapter):
    kind = "ashby"
    completeness = Completeness.FULL

    @property
    def org(self) -> str:
        return self.company.source.org  # type: ignore[union-attr]

    def probe_requests(self) -> list[ProbeRequest]:
        return [ProbeRequest(f"{self.org}_jobs", "GET", API.format(org=self.org), dict(PARAMS))]

    def list_postings(self) -> Iterator[RawPosting]:
        data = self.fetch_json(API.format(org=self.org), params=dict(PARAMS))
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise SourceError(f"{self.name}: unexpected payload (no 'jobs' list)")
        now = self.clock.now()
        for job in data["jobs"]:
            try:
                if job.get("isListed") is False:
                    continue
                yield self._posting(job, now)
            except (KeyError, TypeError, ValueError, AttributeError) as e:
                self.skip(f"job {job.get('id') if isinstance(job, dict) else '?'}", e)

    def _posting(self, job: dict[str, Any], now) -> RawPosting:
        published = parse_iso(job.get("publishedAt"))
        company = self.company
        remote = job.get("isRemote") is True or job.get("workplaceType") == "Remote"
        return RawPosting(
            source=self.name,
            source_job_id=str(job["id"]),
            title=job["title"].strip(),
            company_name=company.name if company else None,
            company_id=company.id if company else None,
            locations_raw=_locations(job),
            url=job["jobUrl"],
            apply_url=job.get("applyUrl") or job["jobUrl"],
            description_text=(job.get("descriptionPlain") or "").strip() or None,
            description_is_partial=False,
            published_at=published.at,
            published_precision=published.precision,
            posted_relative_text=None,
            salary_raw=_salary(job),
            employment_type=_EMPLOYMENT.get(job.get("employmentType") or ""),
            remote_hint="remote" if remote else None,
            requisition_id=None,
            retrieved_at=now,
            extra={"department": job.get("department"), "workplace_type": job.get("workplaceType")},
        )
