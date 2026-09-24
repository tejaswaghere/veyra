"""Jibe / iCIMS career-site API (HANDOFF §6). `completeness = SEARCH` (location-filtered queries).

Verified against recorded fixtures (tests/fixtures/jibe/, Sep 2026). Differences from the spec:
- envelope `{"jobs": [{"data": {...}}], "totalCount": n, "count": n, ...}`; each job sits under `data`.
- `page` is 1-based; pages hold up to `limit` jobs. Paginate until `totalCount` is reached, a page is
  empty, or `max_pages`.
- the `location` filter is honoured by some tenants (ZS) and **ignored** by others (Avalara returns every
  job worldwide for both "Pune" and "India"), so both queries are run and deduped by `req_id`; the broad
  filter drops the foreign jobs.
- `description`, `responsibilities` and `qualifications` are plain text → joined as the JD.
- `city/state/country` + `additional_locations[]`; `posted_date` is ISO with `+0000` → exact date.
- public posting page: `{base}/jobs/{slug}?lang=en-us` (verified 200); `apply_url` is the iCIMS login flow.
- not mapped in V1: `posting_expiry_date` (a real deadline) and Avalara's unlabeled pay tags (`tags2/3`).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from veyra.models import Completeness, RawPosting
from veyra.normalize.dates import parse_iso
from veyra.sources.base import ProbeRequest, SourceAdapter, SourceError

LOCATION_QUERIES = ("Pune", "India")
_EMPLOYMENT = {"FULL_TIME": "full_time", "INTERN": "intern", "INTERNSHIP": "intern", "CONTRACTOR": "contract",
               "CONTRACT": "contract", "TEMPORARY": "contract"}  # fmt: skip


def _place(d: dict[str, Any]) -> str | None:
    parts = [d.get("city") or d.get("location_name"), d.get("state"), d.get("country")]
    text = ", ".join(dict.fromkeys(p.strip() for p in parts if p and p.strip()))
    return text or None


class JibeAdapter(SourceAdapter):
    kind = "jibe"
    completeness = Completeness.SEARCH

    @property
    def base(self) -> str:
        return self.company.source.base  # type: ignore[union-attr]

    def _params(self, location: str, page: int) -> dict[str, Any]:
        return {"location": location, "limit": self.cfg.page_limit, "page": page}  # type: ignore[attr-defined]

    def probe_requests(self) -> list[ProbeRequest]:
        return [
            ProbeRequest(
                f"{self.company.id}_{q.lower()}_p1", "GET", f"{self.base}/api/jobs", self._params(q, 1)
            )  # type: ignore[union-attr]
            for q in LOCATION_QUERIES
        ]

    def list_postings(self) -> Iterator[RawPosting]:
        seen: set[str] = set()
        now = self.clock.now()
        for query in LOCATION_QUERIES:
            for page in range(1, self.cfg.max_pages + 1):  # type: ignore[attr-defined]
                data = self.fetch_json(f"{self.base}/api/jobs", params=self._params(query, page))
                if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
                    raise SourceError(f"{self.name}: unexpected payload (no 'jobs' list)")
                jobs = data["jobs"]
                for item in jobs:
                    job = item.get("data") if isinstance(item, dict) else None
                    key = str(job.get("req_id") or job.get("slug")) if isinstance(job, dict) else None
                    if key in seen:
                        continue
                    try:
                        posting = self._posting(job, now)  # type: ignore[arg-type]
                    except (AttributeError, KeyError, TypeError, ValueError) as e:
                        self.skip(f"job {key or '?'}", e)
                        continue
                    seen.add(key)  # type: ignore[arg-type]
                    yield posting
                total = data.get("totalCount")
                if not jobs or (isinstance(total, int) and page * self.cfg.page_limit >= total):  # type: ignore[attr-defined]
                    break
            else:
                self.notes.append(f"{query}: stopped at max_pages={self.cfg.max_pages}")  # type: ignore[attr-defined]

    def _posting(self, d: dict[str, Any], now) -> RawPosting:
        locations = [_place(d), *(_place(a) for a in d.get("additional_locations") or ())]
        jd = "\n\n".join(
            s.strip()
            for s in (d.get("description"), d.get("responsibilities"), d.get("qualifications"))
            if s and s.strip()
        )
        posted = parse_iso(d.get("posted_date"))
        company = self.company
        return RawPosting(
            source=self.name,
            source_job_id=str(d["req_id"]),
            title=d["title"].strip(),
            company_name=d.get("hiring_organization") or (company.name if company else None),
            company_id=company.id if company else None,
            locations_raw=tuple(dict.fromkeys(loc for loc in locations if loc)),
            url=f"{self.base}/jobs/{d['slug']}?lang={d.get('language') or 'en-us'}",
            apply_url=d.get("apply_url"),
            description_text=jd or None,
            description_is_partial=False,
            published_at=posted.at,
            published_precision=posted.precision,
            posted_relative_text=None,
            salary_raw=None,
            employment_type=_EMPLOYMENT.get(str(d.get("employment_type") or "").upper()),
            remote_hint=None,
            requisition_id=str(d["req_id"]),
            retrieved_at=now,
            extra={"posting_expiry_date": d.get("posting_expiry_date")},
        )
