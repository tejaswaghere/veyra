"""Greenhouse job board API (HANDOFF §6). `completeness = FULL`: the board lists every open job.

Verified against recorded fixtures (tests/fixtures/greenhouse/, Sep 2026):
- envelope `{"jobs": [...], "meta": {"total": n}}`; `content=true` includes HTML-escaped HTML descriptions.
- `location.name` is free text ("Pune, IN; Remote", "Chicago, IL"); `offices[].location` is a full
  "City, State, Country" when present, so offices are preferred and `location.name` is the fallback.
- `first_published` is present on every job → exact publish date. `updated_at` is never used as a date.
- `pay_input_ranges` only appears with `?pay_transparency=true` (off by default, not mapped in V1).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from veyra.models import Completeness, RawPosting
from veyra.normalize.dates import parse_iso
from veyra.normalize.text import strip_html
from veyra.sources.base import ProbeRequest, SourceAdapter, SourceError

API = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs"


def _locations(job: dict[str, Any]) -> tuple[str, ...]:
    offices = [o["location"].strip() for o in job.get("offices") or () if (o.get("location") or "").strip()]
    if offices:
        return tuple(dict.fromkeys(offices))
    name = ((job.get("location") or {}).get("name") or "").strip()
    return (name,) if name else ()


class GreenhouseAdapter(SourceAdapter):
    kind = "greenhouse"
    completeness = Completeness.FULL

    @property
    def board(self) -> str:
        return self.company.source.board  # type: ignore[union-attr]

    def probe_requests(self) -> list[ProbeRequest]:
        return [ProbeRequest(f"{self.board}_jobs", "GET", API.format(board=self.board), {"content": "true"})]

    def list_postings(self) -> Iterator[RawPosting]:
        data = self.fetch_json(API.format(board=self.board), params={"content": "true"})
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise SourceError(f"{self.name}: unexpected payload (no 'jobs' list)")
        now = self.clock.now()
        for job in data["jobs"]:
            try:
                yield self._posting(job, now)
            except (KeyError, TypeError, ValueError) as e:
                self.skip(f"job {job.get('id') if isinstance(job, dict) else '?'}", e)

    def _posting(self, job: dict[str, Any], now) -> RawPosting:
        published = parse_iso(job.get("first_published"))
        company = self.company
        return RawPosting(
            source=self.name,
            source_job_id=str(job["id"]),
            title=job["title"].strip(),
            company_name=job.get("company_name") or (company.name if company else None),
            company_id=company.id if company else None,
            locations_raw=_locations(job),
            url=job["absolute_url"],
            apply_url=job["absolute_url"],
            description_text=strip_html(job.get("content")),
            description_is_partial=False,
            published_at=published.at,
            published_precision=published.precision,
            posted_relative_text=None,
            salary_raw=None,
            employment_type=None,
            remote_hint=None,
            requisition_id=(str(job["requisition_id"]).strip() or None)
            if job.get("requisition_id")
            else None,
            retrieved_at=now,
            extra={"updated_at": job.get("updated_at")},
        )
