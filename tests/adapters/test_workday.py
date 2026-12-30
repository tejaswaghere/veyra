"""Workday contract tests (HANDOFF §13): recorded fixtures, India facet, pagination quirks, search mode,
"30+ Days Ago", "2 Locations" + detail, the limit cap, 429 global backoff, 422 tenant retry."""

from __future__ import annotations

import copy
import json

import httpx
import pytest
import respx

from tests.adapters.conftest import company, recorded
from veyra.config import VeyraConfig
from veyra.models import Completeness, DatePrecision
from veyra.normalize.dates import parse_iso
from veyra.normalize.locations import parse_location
from veyra.sources.base import SourceError
from veyra.sources.workday import WorkdayAdapter, _walk_facets, india_facet

INDIA = "c4f78be1a8f14da0ab49ce1162348a5e"
TENANTS = ["redhat", "mastercard", "crowdstrike", "citi", "cohesity"]


def adapter(cfg: VeyraConfig, http, clock, cid: str, **overrides) -> WorkdayAdapter:
    wcfg = cfg.sources.sources.workday.model_copy(update=overrides)
    return WorkdayAdapter(wcfg, company(cfg, cid), http, clock, locations=cfg.profile.locations)


def api(cfg: VeyraConfig, cid: str) -> str:
    s = company(cfg, cid).source
    return f"https://{s.host}/wday/cxs/{s.tenant}/{s.site}"


class FakeWorkday:
    """Serves recorded pages the way the live API does: facet-less page 0 → `<cid>_list_p0`; India pages by
    offset (`total` only on page 0, offsets past the end return page 0 again); details by externalPath."""

    def __init__(self, cid: str, *, list_p0=None, india_pages=None, detail=None):
        self.cid = cid
        self.list_p0 = list_p0 if list_p0 is not None else recorded("workday", f"{cid}_list_p0")
        self.india = india_pages if india_pages is not None else [
            recorded("workday", f"{cid}_india_p0"), recorded("workday", f"{cid}_india_p1")]  # fmt: skip
        self.detail = detail if detail is not None else recorded("workday", f"{cid}_india_detail")
        self.bodies: list[dict] = []
        self.details: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            self.details.append(request.url.path)
            return httpx.Response(200, json=self.detail)
        body = json.loads(request.content)
        self.bodies.append(body)
        if not body["appliedFacets"]:
            return httpx.Response(200, json=self.list_p0)
        n = body["offset"] // body["limit"]
        page = copy.deepcopy(self.india[n] if n < len(self.india) else self.india[0])
        if n > 0:
            page["total"] = 0
        return httpx.Response(200, json=page)


def route(cfg: VeyraConfig, fake: FakeWorkday) -> respx.Route:
    return respx.route(url__startswith=api(cfg, fake.cid)).mock(side_effect=fake)


# ── India facet discovery ─────────────────────────────────────────────────────


def classifier(cfg: VeyraConfig):
    return lambda text: parse_location(text, cfg.profile.locations).country == "India"


@pytest.mark.parametrize("cid", ["redhat", "crowdstrike", "citi", "cohesity"])
def test_india_country_facet(cid: str, cfg) -> None:
    (values,) = india_facet(recorded("workday", f"{cid}_list_p0")["facets"], classifier(cfg)).values()
    assert values == [INDIA]  # the same country id on every tenant


@pytest.mark.parametrize(
    ("cid", "jobs", "includes"),
    [
        ("mastercard", 251, "Pune, India"),
        ("barclays", 396, "Pune, Gera Commerzone SEZ"),  # office names, no country
        ("fis", 123, "IND PUNE FL7"),  # "IND" codes
        ("broadcom", 74, "IND-Bangalore Electronic City - S1"),
        ("qualys", 106, "Pune"),  # bare "Pune" (105 jobs) as well as a 1-job city value "India"
    ],
)
def test_india_location_facets(cid: str, jobs: int, includes: str, cfg) -> None:
    facets = recorded("workday", f"{cid}_list_p0")["facets"]
    ((param, ids),) = india_facet(facets, classifier(cfg)).items()
    leaves = {v["id"]: v for _, _, v in _walk_facets(facets)}
    names = [leaves[i]["descriptor"] for i in ids]
    assert param == "locations" and includes in names
    assert sum(leaves[i].get("count") or 0 for i in ids) == jobs
    assert not any("Indiana" in n for n in names)


def test_no_facets_means_no_filter() -> None:
    assert india_facet([]) is None
    assert india_facet([{"facetParameter": "a", "values": [{"descriptor": "Germany", "id": "x"}]}]) is None
    job_type = [{"facetParameter": "workerSubType", "descriptor": "Job Type",
                 "values": [{"descriptor": "India Contractor", "id": "y", "count": 3}]}]  # fmt: skip
    assert india_facet(job_type) is None  # only location-like facets count


# ── listing ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("cid", ["redhat", "mastercard", "crowdstrike", "cohesity"])
@respx.mock
def test_full_listing_parses_recordings(cid: str, cfg, http, clock) -> None:
    fake = FakeWorkday(cid)
    route(cfg, fake)
    a = adapter(cfg, http, clock, cid)
    postings = list(a.list_postings())

    p0, p1 = recorded("workday", f"{cid}_india_p0"), recorded("workday", f"{cid}_india_p1")
    total = p0["total"]
    expected = {p["externalPath"] for p in p0["jobPostings"]}
    if total > 20:
        expected |= {p["externalPath"] for p in p1["jobPostings"]}
    assert {p.source_job_id for p in postings} == expected and a.errors == 0
    assert a.completeness == Completeness.FULL
    assert all(b["limit"] <= 20 for b in fake.bodies)  # the limit cap
    assert [b["offset"] for b in fake.bodies[1:]] == list(
        range(0, total, 20)
    )  # every page up to page 0's total
    assert all(
        b["appliedFacets"] == india_facet(fake.list_p0["facets"], classifier(cfg)) for b in fake.bodies[1:]
    )
    for p in postings:
        assert p.url.startswith(
            f"https://{company(cfg, cid).source.host}/{company(cfg, cid).source.site}/job/"
        )
        assert p.posted_relative_text and p.published_precision == DatePrecision.UNKNOWN
        assert p.description_text is None and p.company_id == cid


@respx.mock
def test_pagination_stops_at_page0_total_although_pages_repeat(cfg, http, clock) -> None:
    fake = FakeWorkday("redhat")  # 5 India jobs; "page 1" is page 0 again with total 5
    route(cfg, fake)
    postings = list(adapter(cfg, http, clock, "redhat").list_postings())
    assert len(postings) == 5 and len(fake.bodies) == 2  # discovery + one India page


@respx.mock
def test_truncated_full_listing_is_an_error(cfg, http, clock) -> None:
    fake = FakeWorkday("mastercard")  # 250 India jobs, cap at 1 page
    route(cfg, fake)
    a = adapter(cfg, http, clock, "mastercard", max_pages_full=1)
    assert len(list(a.list_postings())) == 20
    assert a.errors == 1 and any("stopped at 1 pages of 250" in n for n in a.notes)


@respx.mock
def test_search_mode_queries_each_text_with_the_india_facet(cfg, http, clock) -> None:
    fake = FakeWorkday("citi")
    route(cfg, fake)
    a = adapter(cfg, http, clock, "citi", max_pages_per_query=2)
    postings = list(a.list_postings())
    texts = company(cfg, "citi").source.search_texts
    early = cfg.sources.sources.workday.early_career_search_texts
    searched = [b["searchText"] for b in fake.bodies[1:]]
    assert a.completeness == Completeness.SEARCH
    assert early and not set(early) & set(texts)
    # the company's own texts (2 pages each), then the programme searches (1 page each)
    assert searched == [t for t in texts for _ in range(2)] + list(early)
    assert len(postings) == len({p.source_job_id for p in postings})  # deduped by externalPath
    assert a.errors == 0  # a capped *search* is expected, not an error


@respx.mock
def test_no_india_facet_lists_unfiltered(cfg, http, clock) -> None:
    p0 = recorded("workday", "redhat_list_p0")
    p0["facets"], p0["total"] = [], len(p0["jobPostings"])
    fake = FakeWorkday("redhat", list_p0=p0)
    route(cfg, fake)
    a = adapter(cfg, http, clock, "redhat")
    assert len(list(a.list_postings())) == len(p0["jobPostings"])
    assert len(fake.bodies) == 1 and "no India facet" in a.notes[0]  # page 0 reused, not refetched


def test_30_plus_days_and_placeholder_locations(cfg, http, clock) -> None:
    items = recorded("workday", "crowdstrike_india_p1")["jobPostings"]
    a = adapter(cfg, http, clock, "crowdstrike")
    parsed = [a._posting(i, clock.now()) for i in items]
    assert any(p.posted_relative_text == "Posted 30+ Days Ago" for p in parsed)
    two = next(
        i
        for i in recorded("workday", "crowdstrike_india_p0")["jobPostings"]
        if i["locationsText"] == "2 Locations"
    )
    assert a._posting(two, clock.now()).locations_raw == ("2 Locations",)


def test_req_id_ignores_bullet_noise(cfg, http, clock) -> None:
    a = adapter(cfg, http, clock, "cohesity")
    item = {
        "title": "x",
        "externalPath": "/job/Pune/Software-Engineer-4_R04561-1",
        "bulletFields": ["R04561", "1"],
    }
    assert a._posting(item, clock.now()).requisition_id == "R04561"


# ── detail ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("cid", TENANTS)
@respx.mock
def test_enrich_maps_detail(cid: str, cfg, http, clock) -> None:
    fake = FakeWorkday(cid)
    route(cfg, fake)
    a = adapter(cfg, http, clock, cid)
    listed = recorded("workday", f"{cid}_india_p0")["jobPostings"][0]
    info = fake.detail["jobPostingInfo"]
    p = a.enrich(a._posting(listed, clock.now()))
    assert fake.details == [
        f"/wday/cxs/{company(cfg, cid).source.tenant}/{company(cfg, cid).source.site}{listed['externalPath']}"
    ]
    assert p.published_at == parse_iso(info["startDate"]).at and p.published_precision == DatePrecision.DAY
    assert p.requisition_id == info["jobReqId"]
    assert p.description_text and "<" not in p.description_text
    assert p.locations_raw[0].startswith(info["location"]) and "India" in p.locations_raw[0]
    assert p.apply_url == info["externalUrl"]


def test_detail_adds_country_to_bare_primary_location(cfg, http, clock) -> None:
    detail = recorded("workday", "redhat_india_detail")  # "Bangalore - Carina", country India
    with respx.mock:
        route(cfg, FakeWorkday("redhat", detail=detail))
        a = adapter(cfg, http, clock, "redhat")
        p = a.enrich(a._posting(recorded("workday", "redhat_india_p0")["jobPostings"][0], clock.now()))
    assert p.locations_raw[0] == "Bangalore - Carina, India"


# ── shared contract + rate limits ─────────────────────────────────────────────


@respx.mock
def test_empty_listing(cfg, http, clock) -> None:
    empty = {"total": 0, "jobPostings": [], "facets": []}
    route(cfg, FakeWorkday("redhat", list_p0=empty))
    a = adapter(cfg, http, clock, "redhat")
    assert list(a.list_postings()) == [] and a.errors == 0


@respx.mock
def test_malformed_item_is_skipped_and_counted(cfg, http, clock) -> None:
    p0 = recorded("workday", "redhat_india_p0")
    del p0["jobPostings"][0]["title"]
    route(cfg, FakeWorkday("redhat", india_pages=[p0]))
    a = adapter(cfg, http, clock, "redhat")
    assert len(list(a.list_postings())) == 4 and a.errors == 1 and a.notes


@respx.mock
def test_http_500_is_a_source_error(cfg, http, clock) -> None:
    respx.route(url__startswith=api(cfg, "redhat")).respond(500)
    with pytest.raises(SourceError, match="HTTP 500"):
        list(adapter(cfg, http, clock, "redhat").list_postings())


@respx.mock
def test_429_uses_one_global_backoff_then_marks_partial(cfg, http, clock, sleeps) -> None:
    rh = FakeWorkday("redhat")
    calls = {"n": 0}

    def first_call_limited(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(429) if calls["n"] == 1 else rh(request)

    respx.route(url__startswith=api(cfg, "redhat")).mock(side_effect=first_call_limited)
    respx.route(url__startswith=api(cfg, "mastercard")).respond(429)

    redhat = adapter(cfg, http, clock, "redhat", global_backoff_seconds=60)
    assert len(list(redhat.list_postings())) == 5 and redhat.errors == 0  # backed off once, then fine
    assert 60 in [round(s) for s in sleeps] and any("global Workday backoff" in n for n in redhat.notes)

    mc = adapter(cfg, http, clock, "mastercard")  # same run: the backoff is already used
    assert list(mc.list_postings()) == []
    assert mc.errors == 1 and any("HTTP 429" in n for n in mc.notes)
    assert mc.stop_details and mc.issue == "listing HTTP 429"


@respx.mock
def test_rate_limited_detail_stops_further_detail_fetches(cfg, http, clock) -> None:
    http.hold_group("workday", 0)  # this run's backoff is already spent
    r = respx.route(url__startswith=api(cfg, "redhat"), method="GET").respond(429)
    a = adapter(cfg, http, clock, "redhat")
    items = recorded("workday", "redhat_india_p0")["jobPostings"][:3]
    for item in items:
        p = a._posting(item, clock.now())
        assert a.enrich(p) is p  # unchanged list-level posting
    assert r.call_count == 1 and a.errors == 1
    assert a.stop_details and a.issue == "detail HTTP 429"


@respx.mock
def test_422_retries_with_underscored_tenant(cfg, http, clock) -> None:
    hyphen = company(cfg, "redhat").model_copy(
        update={"source": company(cfg, "redhat").source.model_copy(update={"tenant": "red-hat"})}
    )
    bad = respx.route(url__startswith="https://redhat.wd5.myworkdayjobs.com/wday/cxs/red-hat/").respond(422)
    fake = FakeWorkday("redhat")
    good = respx.route(url__startswith="https://redhat.wd5.myworkdayjobs.com/wday/cxs/red_hat/").mock(
        side_effect=fake
    )
    a = WorkdayAdapter(cfg.sources.sources.workday, hyphen, http, clock)
    assert len(list(a.list_postings())) == 5
    assert bad.call_count == 1 and good.called and a.tenant == "red_hat"


@respx.mock
def test_do_not_retry_before_provider_cooldown(cfg, http, clock):
    route = respx.route(url__startswith=api(cfg, "redhat")).respond(429, headers={"Retry-After": "600"})
    a = adapter(cfg, http, clock, "redhat", global_backoff_seconds=60)
    assert list(a.list_postings()) == []
    assert route.call_count == 1 and a.stop_details and a.issue == "listing HTTP 429"


@respx.mock
def test_missing_listing_array_cannot_drive_closures(cfg, http, clock):
    respx.route(url__startswith=api(cfg, "redhat")).respond(json={"error": "unavailable"})
    with pytest.raises(SourceError):
        list(adapter(cfg, http, clock, "redhat").list_postings())
