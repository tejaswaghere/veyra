"""Adzuna search API (HANDOFF §6). `completeness = STREAM`.

Verified against a recorded response (tests/fixtures/adzuna/, Sep 2026):
- envelope `{"count": n, "results": [...]}`; results sorted by date; `created` is ISO UTC (exact).
- `description` is a snippet ending in "…" → `description_is_partial=True` (fit uses the partial-JD floor).
- **`redirect_url` carries the App ID** (`?utm_source=<app id>`): every `utm_*` parameter is dropped before
  the URL is stored, shown in Telegram, written to the CSV or committed to `veyra-state`.
- `location.display_name` ("Deccan Gymkhana, Pune") + `location.area` (country first) → the country is
  appended when the display name lacks it.
- `salary_min/max` with `salary_is_predicted == "1"` → `is_estimated` (stored, never shown or scored).
  Adzuna does not state the period. Amounts ≥ ₹1,00,000 are read as annual (Adzuna's convention); smaller ones
  (the recording has "12000–15000") keep an unknown period: displayed as stated, never annualised or scored.
- `contract_type` "contract" → contract; else `contract_time` "full_time" → full_time.
- Calls: for each page number, every `what × where` query (page 1 of all queries first), while the query
  still has more results, until the call budget (`state/adzuna_budget.json`) runs out. A budget used up
  before the first call → status `skipped`; mid-run → the run stops there with a note.
- **Experience check** (`experience_check`): the snippet rarely shows the experience line, but Adzuna's
  search reads the whole ad. After the role queries, `what_phrase="N years"` searches run per city and
  category of the jobs found (smallest N first, ≤ `max_calls`, within the budget); a job returned by one gets
  `extra["full_ad_years"]` = the smallest such N. "N years" also matches the end of a range ("1-3 years"),
  so this is evidence, not a parsed requirement: the gate sends such jobs to review, never rejects them.
"""

from __future__ import annotations

import dataclasses
import os
from collections.abc import Iterator
from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from veyra.config.models import AdzunaCfg
from veyra.http import HttpClient
from veyra.models import Completeness, RawPosting, SalaryRaw
from veyra.normalize.dates import parse_iso
from veyra.normalize.text import strip_html
from veyra.sources.base import ProbeRequest, SourceAdapter, SourceError, SourceSkipped, failure_code
from veyra.sources.budget import BudgetExhausted, CallBudget

API = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
ANNUAL_FLOOR_INR = 100_000


def clean_url(url: str) -> str:
    """Drop `utm_*` parameters: Adzuna puts the App ID in `utm_source`."""
    parts = urlsplit(url)
    query = [
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.lower().startswith("utm_")
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def _locations(job: dict[str, Any]) -> tuple[str, ...]:
    loc = job.get("location") or {}
    name = (loc.get("display_name") or "").strip()
    country = ((loc.get("area") or [None])[0] or "").strip()
    if name and country and country.lower() not in name.lower():
        name = f"{name}, {country}"
    return (name,) if name else ((country,) if country else ())


def _salary(job: dict[str, Any]) -> SalaryRaw | None:
    lo, hi = job.get("salary_min"), job.get("salary_max")
    if lo is None and hi is None:
        return None
    amounts = [float(v) for v in (lo, hi) if v is not None]
    return SalaryRaw(
        min=float(lo) if lo is not None else None,
        max=float(hi) if hi is not None else None,
        currency="INR",
        period="year" if min(amounts) >= ANNUAL_FLOOR_INR else None,
        is_estimated=str(job.get("salary_is_predicted")) == "1",
        source_field="adzuna.salary_min/max",
    )


def _employment(job: dict[str, Any]) -> str | None:
    if job.get("contract_type") == "contract":
        return "contract"
    return "full_time" if job.get("contract_time") == "full_time" else None


class AdzunaAdapter(SourceAdapter):
    kind = "adzuna"
    completeness = Completeness.STREAM

    def __init__(self, cfg: AdzunaCfg, company, http: HttpClient, clock, *, budget: CallBudget | None = None):
        super().__init__(cfg, company, http, clock)
        self.budget = budget if budget is not None else CallBudget.load(cfg.budget, None)
        self.calls = 0

    def _keys(self) -> tuple[str, str]:
        app_id, app_key = (
            os.environ.get("ADZUNA_APP_ID", "").strip(),
            os.environ.get("ADZUNA_APP_KEY", "").strip(),
        )
        if not app_id or not app_key:
            raise SourceSkipped("no ADZUNA_APP_ID / ADZUNA_APP_KEY")
        return app_id, app_key

    def _params(self, what: str | None, where: str) -> dict[str, object]:
        app_id, app_key = self._keys()
        cfg: AdzunaCfg = self.cfg  # type: ignore[assignment]
        params = {"app_id": app_id, "app_key": app_key, "what": what, "where": where,
                  "max_days_old": cfg.max_days_old, "sort_by": "date",
                  "results_per_page": cfg.results_per_page, "content-type": "application/json"}  # fmt: skip
        return {k: v for k, v in params.items() if v is not None}

    def probe_requests(self) -> list[ProbeRequest]:
        """One page for the first query (1 call). Query parameters are never printed or saved."""
        cfg: AdzunaCfg = self.cfg  # type: ignore[assignment]
        what, where = cfg.what[0], cfg.where[0]
        name = f"search_{what.replace(' ', '-')}_{where.lower()}_p1"
        return [ProbeRequest(name, "GET", API.format(country=cfg.country, page=1), self._params(what, where))]

    def _search(self, params: dict[str, object], page: int, now: datetime) -> dict[str, Any]:
        self.budget.spend(now)
        self.calls += 1
        cfg: AdzunaCfg = self.cfg  # type: ignore[assignment]
        data = self.fetch_json(API.format(country=cfg.country, page=page), params=params)
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise SourceError(f"{self.name}: unexpected payload (no 'results' list)")
        return data

    def list_postings(self) -> Iterator[RawPosting]:
        cfg: AdzunaCfg = self.cfg  # type: ignore[assignment]
        now = self.clock.now()
        self._keys()
        if self.budget.remaining(now) <= 0:
            raise SourceSkipped(f"Adzuna budget used up ({self.budget.status(now)})")
        postings: dict[str, RawPosting] = {}
        groups: dict[tuple[str, str], set[str]] = {}  # (where, category) → job ids, for the experience check
        queries = [(w, c) for w in cfg.what for c in cfg.where]
        open_queries = dict.fromkeys(queries, True)
        page = 1
        reserve = min(cfg.verification_reserve, cfg.experience_check.max_calls)
        try:
            while any(open_queries.values()):
                for query in queries:
                    if not open_queries[query]:
                        continue
                    if (
                        reserve
                        and cfg.experience_check.enabled
                        and groups
                        and self.budget.remaining(now) <= reserve
                    ):
                        self.notes.append("paused discovery to reserve experience checks")
                        open_queries.clear()
                        break
                    data = self._search(self._params(*query), page, now)
                    results = data["results"]
                    for job in results:
                        jid = str(job.get("id")) if isinstance(job, dict) else None
                        if jid in postings:
                            continue
                        try:
                            posting = self._posting(job, now)
                        except (AttributeError, KeyError, TypeError, ValueError) as e:
                            self.skip(f"job {jid or '?'}", e)
                            continue
                        postings[jid] = posting  # type: ignore[index]
                        if posting.extra.get("category"):
                            groups.setdefault((query[1], posting.extra["category"]), set()).add(jid)  # type: ignore[arg-type]
                    count = int(data.get("count") or 0)
                    open_queries[query] = bool(results) and page * cfg.results_per_page < count
                page += 1
            try:
                years = self._experience_check(groups, now)
            except SourceError as e:  # the jobs already listed are kept; they just stay unchecked
                self.errors += 1
                self.issue = f"verification {failure_code(e)}"
                self.notes.append(f"experience check failed: {failure_code(e)}")
                years = {}
        except BudgetExhausted as e:
            self.notes.append(f"{e}; stopped after {self.calls} calls")
            years = {}
        for jid, posting in postings.items():
            if jid in years:
                posting = dataclasses.replace(posting, extra={**posting.extra, "full_ad_years": years[jid]})
            yield posting

    def _experience_check(self, groups: dict[tuple[str, str], set[str]], now: datetime) -> dict[str, int]:
        """job id → smallest N whose `"N years"` phrase search (same city + category) returned the job."""
        check = self.cfg.experience_check  # type: ignore[attr-defined]
        if not check.enabled or not groups:
            return {}
        found: dict[str, int] = {}
        calls, complete = 0, True
        ordered = sorted(groups.items(), key=lambda g: -len(g[1]))  # the biggest groups first
        for n in check.years:
            for (where, category), ids in ordered:
                for page in range(1, check.max_pages_per_phrase + 1):
                    if calls >= check.max_calls or self.budget.remaining(now) <= 0:
                        self.notes.append(f"experience check stopped at '{n} years' ({calls} calls)")
                        return found
                    params = {**self._params(None, where), "what_phrase": f"{n} years", "category": category}
                    data = self._search(params, page, now)
                    calls += 1
                    for job in data["results"]:
                        jid = str(job.get("id")) if isinstance(job, dict) else None
                        if jid in ids:
                            found.setdefault(jid, n)
                    if page * self.cfg.results_per_page >= int(data.get("count") or 0):  # type: ignore[attr-defined]
                        break
                else:
                    complete = False  # more pages than max_pages_per_phrase
        if not complete:
            self.notes.append(
                "experience check: some phrase searches had more than max_pages_per_phrase pages"
            )
        return found

    def _posting(self, job: dict[str, Any], now: datetime) -> RawPosting:
        created = parse_iso(job.get("created"))
        description = strip_html(job.get("description"))
        return RawPosting(
            source=self.name,
            source_job_id=str(job["id"]),
            title=strip_html(job["title"]).strip(),  # type: ignore[union-attr]
            company_name=((job.get("company") or {}).get("display_name") or "").strip() or None,
            company_id=None,  # resolved from the name via company aliases
            locations_raw=_locations(job),
            url=clean_url(job["redirect_url"]),
            apply_url=None,
            description_text=description or None,
            description_is_partial=True,
            published_at=created.at,
            published_precision=created.precision,
            posted_relative_text=None,
            salary_raw=_salary(job),
            employment_type=_employment(job),
            remote_hint=None,
            requisition_id=None,
            retrieved_at=now,
            extra={"category": (job.get("category") or {}).get("tag")},
        )
