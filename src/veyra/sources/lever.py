"""Lever postings API (HANDOFF §6). `completeness = FULL`.

Verified against recorded fixtures (tests/fixtures/lever/, Sep 2026):
- a bare JSON list of postings.
- `categories.location` plus `categories.allLocations` (multi-location); `country` is an ISO code ("IN").
- `createdAt` is epoch milliseconds → exact date.
- description = `descriptionPlain` + each `lists[]` section (`text` heading, HTML `content`)
  + `additionalPlain`.
- `workplaceType` is onsite | hybrid | remote. `salaryRange` is absent in the recording; it's mapped per
  Lever's documented shape `{min, max, currency, interval: "per-year-salary" | "per-month-salary" | …}`.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from veyra.models import Completeness, RawPosting, SalaryRaw
from veyra.normalize.dates import from_epoch_ms
from veyra.normalize.text import strip_html
from veyra.sources.base import ProbeRequest, SourceAdapter, SourceError

API = "https://api.lever.co/v0/postings/{site}"
_INTERVALS = {
    "per-year-salary": "year",
    "per-month-salary": "month",
    "per-day-wage": "day",
    "per-hour-wage": "hour",
}
_COMMITMENT = {"full-time": "full_time", "intern": "intern", "internship": "intern", "contract": "contract",
               "apprentice": "apprentice", "apprenticeship": "apprentice"}  # fmt: skip


def _description(p: dict[str, Any]) -> str | None:
    parts = [p.get("descriptionPlain") or ""]
    for section in p.get("lists") or ():
        heading = (section.get("text") or "").strip()
        body = strip_html(section.get("content")) or ""
        parts.append(f"{heading}\n{body}".strip())
    parts.append(p.get("additionalPlain") or "")
    text = "\n\n".join(s.strip() for s in parts if s and s.strip())
    return text or None


def _salary(p: dict[str, Any]) -> SalaryRaw | None:
    s = p.get("salaryRange")
    if not isinstance(s, dict) or (s.get("min") is None and s.get("max") is None):
        return None
    return SalaryRaw(
        min=float(s["min"]) if s.get("min") is not None else None,
        max=float(s["max"]) if s.get("max") is not None else None,
        currency=s.get("currency"),
        period=_INTERVALS.get(s.get("interval") or ""),  # type: ignore[arg-type]
        is_estimated=False,
        source_field="lever.salaryRange",
    )


class LeverAdapter(SourceAdapter):
    kind = "lever"
    completeness = Completeness.FULL

    @property
    def site(self) -> str:
        return self.company.source.site  # type: ignore[union-attr]

    def probe_requests(self) -> list[ProbeRequest]:
        return [ProbeRequest(f"{self.site}_postings", "GET", API.format(site=self.site), {"mode": "json"})]

    def list_postings(self) -> Iterator[RawPosting]:
        data = self.fetch_json(API.format(site=self.site), params={"mode": "json"})
        if not isinstance(data, list):
            raise SourceError(f"{self.name}: unexpected payload (expected a list of postings)")
        now = self.clock.now()
        for p in data:
            try:
                yield self._posting(p, now)
            except (KeyError, TypeError, ValueError) as e:
                self.skip(f"posting {p.get('id') if isinstance(p, dict) else '?'}", e)

    def _posting(self, p: dict[str, Any], now) -> RawPosting:
        cats = p.get("categories") or {}
        locations = [cats.get("location"), *(cats.get("allLocations") or ())]
        created = from_epoch_ms(p.get("createdAt"))
        commitment = (cats.get("commitment") or "").strip().lower()
        company = self.company
        return RawPosting(
            source=self.name,
            source_job_id=str(p["id"]),
            title=p["text"].strip(),
            company_name=company.name if company else None,
            company_id=company.id if company else None,
            locations_raw=tuple(dict.fromkeys(loc.strip() for loc in locations if loc and loc.strip())),
            url=p["hostedUrl"],
            apply_url=p.get("applyUrl"),
            description_text=_description(p),
            description_is_partial=False,
            published_at=created.at,
            published_precision=created.precision,
            posted_relative_text=None,
            salary_raw=_salary(p),
            employment_type=_COMMITMENT.get(commitment),
            remote_hint="remote" if p.get("workplaceType") == "remote" else None,
            requisition_id=None,
            retrieved_at=now,
            extra={"country": p.get("country"), "workplace_type": p.get("workplaceType")},
        )
