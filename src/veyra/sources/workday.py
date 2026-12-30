"""Workday CXS career-site API (HANDOFF §6). Completeness: FULL for `mode: full`, SEARCH for `mode: search`.

Verified against recorded fixtures (tests/fixtures/workday/, Sep 2026). Beyond the spec:
- **India slice.** Page 0 of an unfiltered listing carries `facets`; the India filter is found there:
  the value "India" of a *country* facet (same id on every tenant seen), else every *location* value the
  location parser places in India – tenants name offices freely: "Pune, India" (Mastercard), "IND PUNE FL7"
  (FIS), "IND-Bangalore Electronic City" (Broadcom), "Pune, Gera Commerzone SEZ" (Barclays), bare "Pune"
  next to a 1-job "India" (Qualys); "Remote - Indiana" never matches. Listings and searches then run with
  `appliedFacets`, so `mode: full` means "every open job in India" – complete enough for closure inference
  (1,075 Mastercard jobs → ~250). Without any India facet the listing is unfiltered.
- **Pagination.** `total` is reported on page 0 only (later pages say 0), and an offset past the end
  returns page 0 again – so paging stops at page 0's `total`, never at "an empty page", and postings are
  deduped by `externalPath`.
- A `full` listing cut short by `max_pages_full` counts as an error (status partial → no closure inference).
- `mode: search` runs the company's `search_texts`, then `early_career_search_texts` (graduate, trainee,
  campus…) so programme postings whose titles miss the company's own terms are still found.
- `bulletFields` holds the req id plus tenant noise ("R04693", "0"); the id is the value that also appears
  in `externalPath`. The detail's `jobReqId` wins when enriched.
- Detail: `jobDescription` (HTML), `startDate` (YYYY-MM-DD → precision day, overrides "Posted N Days Ago"),
  `location` + `additionalLocations`, `jobRequisitionLocation.country` (added to a primary location that
  names no country, e.g. "Bangalore - Carina"), `remoteType`, `timeType`, `externalUrl`, `endDate`.
- 429: one global Workday backoff per run (`global_backoff_seconds`, shared by all tenants); a second 429
  marks the source partial and moves on. 422 on the first call: retry once with '-' → '_' in the tenant.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

from veyra.config.models import Company, Locations, WorkdayCfg
from veyra.http import HttpClient, HttpError, retry_after_seconds
from veyra.models import Completeness, DatePrecision, RawPosting
from veyra.normalize.dates import parse_iso
from veyra.normalize.locations import parse_location
from veyra.normalize.text import strip_html
from veyra.sources.base import ProbeRequest, SourceAdapter, SourceError

_INDIA_WORD = re.compile(r"\bindia\b", re.IGNORECASE)  # "Pune, India" yes; "Remote - Indiana" no
_LOCATION_FACET = re.compile(r"locat|country|region|state|city|office|site", re.IGNORECASE)
_GROUP = "workday"
_TIME_TYPE = {"full time": "full_time", "full-time": "full_time"}


class RateLimited(Exception):
    """A 429 after the run's one global Workday backoff was already used."""


def _walk_facets(facets: list[dict[str, Any]], parent: str = "") -> Iterator[tuple[str, str, dict[str, Any]]]:
    """(facetParameter, facet label, value) for every leaf value, descending into grouped facets."""
    for facet in facets or ():
        param = facet.get("facetParameter") or ""
        label = f"{parent} {facet.get('descriptor') or ''}".strip()
        for value in facet.get("values") or ():
            if "values" in value and "facetParameter" in value:
                yield from _walk_facets([value], label)
            elif param and value.get("id"):
                yield param, label, value


def india_facet(
    facets: list[dict[str, Any]], is_india: Callable[[str], bool] | None = None
) -> dict[str, list[str]] | None:
    """The applied-facet filter that limits a listing to India, or None when the tenant exposes none.

    `is_india` classifies a location value's name (default: it contains the word India)."""
    is_india = is_india or (lambda text: bool(_INDIA_WORD.search(text)))
    leaves = list(_walk_facets(facets))
    for param, label, value in leaves:
        is_country_facet = "country" in f"{param} {label}".lower()
        if is_country_facet and (value.get("descriptor") or "").strip().lower() == "india":
            return {param: [value["id"]]}
    ids: dict[str, list[str]] = {}
    jobs: dict[str, int] = {}
    for param, label, value in leaves:
        if _LOCATION_FACET.search(f"{param} {label}") and is_india(value.get("descriptor") or ""):
            ids.setdefault(param, []).append(value["id"])
            jobs[param] = jobs.get(param, 0) + int(value.get("count") or 0)
    if not ids:
        return None
    param = max(ids, key=lambda p: jobs[p])  # the facet covering the most India jobs
    return {param: ids[param]}


def _req_id(item: dict[str, Any]) -> str | None:
    path = item.get("externalPath") or ""
    for field in item.get("bulletFields") or ():
        if isinstance(field, str) and len(field) >= 4 and field in path:
            return field
    return None


def _remote(remote_type: str | None) -> str | None:
    return "remote" if remote_type and "remote" in remote_type.lower() else None


class WorkdayAdapter(SourceAdapter):
    kind = "workday"
    completeness = Completeness.FULL

    def __init__(
        self,
        cfg: WorkdayCfg,
        company: Company | None,
        http: HttpClient,
        clock,
        *,
        locations: Locations | None = None,  # profile locations: classifies India facet values
    ):
        super().__init__(cfg, company, http, clock)
        self._is_india = (
            (lambda text: parse_location(text, locations).country == "India") if locations else None
        )
        self.src = company.source  # type: ignore[union-attr]
        self.completeness = Completeness.FULL if self.src.mode == "full" else Completeness.SEARCH  # type: ignore[misc]
        self.enrich_budget = cfg.max_detail_fetches_per_company  # type: ignore[misc]
        self.tenant = self.src.tenant
        self._size = min(cfg.page_size, 20)  # Workday silently returns nothing above 20

    @property
    def api(self) -> str:
        return f"https://{self.src.host}/wday/cxs/{self.tenant}/{self.src.site}"

    def posting_url(self, external_path: str) -> str:
        return f"https://{self.src.host}/{self.src.site}{external_path}"

    # ── transport with the Workday 429/422 policy ────────────────────────────

    def _call(self, method: str, path: str, body: Any = None) -> Any:
        url = f"{self.api}{path}"
        for attempt in (0, 1):
            self.http.wait_group(_GROUP)
            try:
                resp = self.http.request(method, url, json=body, retry_429=False)
            except HttpError as e:
                raise SourceError(str(e)) from None
            if resp.status_code == 429:
                seconds = self.cfg.global_backoff_seconds  # type: ignore[attr-defined]
                delay = retry_after_seconds(resp.headers.get("Retry-After"), self.clock.now())
                if delay is not None and delay > seconds:
                    # A longer provider cooldown is outside this run's retry budget.
                    raise RateLimited("HTTP 429: provider cooldown exceeds retry budget")
                if attempt == 0 and self.http.hold_group(_GROUP, seconds):
                    self.notes.append(f"HTTP 429: global Workday backoff {seconds:g}s")
                    self.http.wait_group(_GROUP)
                    continue
                raise RateLimited(f"{method} {self.src.host}{path}: HTTP 429 after the run's Workday backoff")
            if resp.status_code >= 400:
                raise SourceError(str(HttpError(method, url, resp.status_code)))
            try:
                return resp.json()
            except ValueError:
                raise SourceError(
                    str(HttpError(method, url, resp.status_code, "response is not JSON"))
                ) from None
        raise AssertionError("unreachable")

    def _list(self, facets: dict[str, list[str]], offset: int, search: str) -> dict[str, Any]:
        body = {"appliedFacets": facets, "limit": self._size, "offset": offset, "searchText": search}
        data = self._call("POST", "/jobs", body)
        if not isinstance(data, dict) or not isinstance(data.get("jobPostings"), list):
            raise SourceError(f"{self.name}: unexpected list payload")
        return data

    def _first_page(self) -> dict[str, Any]:
        try:
            return self._list({}, 0, "")
        except SourceError as e:
            if "HTTP 422" in str(e) and "-" in self.tenant:
                self.tenant = self.tenant.replace("-", "_")
                self.notes.append(f"HTTP 422: retried with tenant {self.tenant}")
                return self._list({}, 0, "")
            raise

    # ── listing ──────────────────────────────────────────────────────────────

    def probe_requests(self) -> list[ProbeRequest]:
        """Unfiltered page 0 (for facets), India pages 0–1, and the detail of the first India posting."""
        cid = self.company.id  # type: ignore[union-attr]
        body = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}
        reqs = [ProbeRequest(f"{cid}_list_p0", "POST", f"{self.api}/jobs", json=body)]
        try:
            facets = india_facet(self._list({}, 0, "").get("facets") or [], self._is_india)
            if not facets:
                return reqs
            india = {**body, "appliedFacets": facets}
            reqs += [
                ProbeRequest(f"{cid}_india_p0", "POST", f"{self.api}/jobs", json=india),
                ProbeRequest(f"{cid}_india_p1", "POST", f"{self.api}/jobs", json={**india, "offset": 20}),
            ]
            first = self._list(facets, 0, "")["jobPostings"][0]["externalPath"]
        except (SourceError, RateLimited, KeyError, IndexError):
            return reqs
        return [*reqs, ProbeRequest(f"{cid}_india_detail", "GET", f"{self.api}{first}")]

    def list_postings(self) -> Iterator[RawPosting]:
        now = self.clock.now()
        seen: set[str] = set()
        try:
            first = self._first_page()
            facets = india_facet(first.get("facets") or [], self._is_india)
            if facets is None:
                self.notes.append("no India facet: listing unfiltered")
            if self.src.mode == "full":
                reuse = None if facets else first  # the unfiltered page 0 is already the listing's page 0
                yield from self._paginate(facets or {}, "", self.cfg.max_pages_full, seen, now, reuse)  # type: ignore[attr-defined]
            else:
                cfg = self.cfg
                own = [t for t in self.src.search_texts if t.strip()]
                early = [t for t in cfg.early_career_search_texts if t.strip() and t not in own]  # type: ignore[attr-defined]
                for text in own:
                    yield from self._paginate(facets or {}, text, cfg.max_pages_per_query, seen, now)  # type: ignore[attr-defined]
                for text in early:
                    yield from self._paginate(facets or {}, text, cfg.early_career_max_pages, seen, now)  # type: ignore[attr-defined]
        except RateLimited:
            self.errors += 1
            self.stop_details = True
            self.issue = "listing HTTP 429"
            self.notes.append("HTTP 429; stopped listing")

    def _paginate(
        self,
        facets: dict[str, list[str]],
        search: str,
        max_pages: int,
        seen: set[str],
        now: datetime,
        page0: dict[str, Any] | None = None,
    ) -> Iterator[RawPosting]:
        total = 0
        for page in range(max_pages):
            data = page0 if page == 0 and page0 is not None else self._list(facets, page * self._size, search)
            if page == 0:
                total = int(data.get("total") or 0)
            items = data.get("jobPostings") or []
            for item in items:
                path = item.get("externalPath") if isinstance(item, dict) else None
                if path in seen:
                    continue
                try:
                    posting = self._posting(item, now)
                except (AttributeError, KeyError, TypeError, ValueError) as e:
                    self.skip(f"posting {path or '?'}", e)
                    continue
                seen.add(path)  # type: ignore[arg-type]
                yield posting
            if not items or (page + 1) * self._size >= total:
                return
        label = f"search {search!r}" if search else "listing"
        self.notes.append(f"{label} stopped at {max_pages} pages of {total} jobs")
        if self.src.mode == "full":
            self.errors += 1  # an incomplete FULL listing must not drive closure inference

    def _posting(self, item: dict[str, Any], now: datetime) -> RawPosting:
        path = item["externalPath"]
        company = self.company
        return RawPosting(
            source=self.name,
            source_job_id=path,
            title=item["title"].strip(),
            company_name=company.name if company else None,
            company_id=company.id if company else None,
            locations_raw=(item["locationsText"].strip(),) if item.get("locationsText") else (),
            url=self.posting_url(path),
            apply_url=None,
            description_text=None,
            description_is_partial=False,
            published_at=None,
            published_precision=DatePrecision.UNKNOWN,
            posted_relative_text=item.get("postedOn"),
            salary_raw=None,
            employment_type=None,
            remote_hint=_remote(item.get("remoteType")),
            requisition_id=_req_id(item),
            retrieved_at=now,
            extra={"external_path": path},
        )

    # ── detail ───────────────────────────────────────────────────────────────

    def enrich(self, p: RawPosting) -> RawPosting:
        if self.stop_details:
            return p
        try:
            data = self._call("GET", p.extra["external_path"])
        except RateLimited:
            self.stop_details = True
            self.issue = "detail HTTP 429"
            self.errors += 1
            self.notes.append("HTTP 429; skipped remaining detail fetches")
            return p
        info = data["jobPostingInfo"]
        country = ((info.get("jobRequisitionLocation") or {}).get("country") or {}).get("descriptor") or (
            (info.get("country") or {}).get("descriptor")
        )
        primary = (info.get("location") or "").strip()
        if primary and country and country.lower() not in primary.lower():
            primary = f"{primary}, {country}"
        locations = [primary, *((loc or "").strip() for loc in info.get("additionalLocations") or ())]
        started = parse_iso(info.get("startDate"))
        return dataclasses.replace(
            p,
            title=(info.get("title") or p.title).strip(),
            locations_raw=tuple(dict.fromkeys(loc for loc in locations if loc)) or p.locations_raw,
            description_text=strip_html(info.get("jobDescription")),
            published_at=started.at if started.at else p.published_at,
            published_precision=started.precision if started.at else p.published_precision,
            requisition_id=info.get("jobReqId") or p.requisition_id,
            employment_type=_TIME_TYPE.get((info.get("timeType") or "").strip().lower()),
            remote_hint=_remote(info.get("remoteType")) or p.remote_hint,
            apply_url=info.get("externalUrl") or p.apply_url,
            extra={**p.extra, "end_date": info.get("endDate")},
        )
