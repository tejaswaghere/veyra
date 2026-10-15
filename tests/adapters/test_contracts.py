"""Adapter contract tests (HANDOFF §13): each adapter parses its recorded fixture(s), an empty page, a
malformed item (skipped and counted, not fatal), and HTTP 429/500 (→ SourceError)."""

from __future__ import annotations

import copy
from collections.abc import Callable

import httpx
import pytest
import respx

from tests.adapters.conftest import company, recorded
from veyra.config import VeyraConfig
from veyra.models import DatePrecision
from veyra.normalize.dates import parse_iso
from veyra.sources.ashby import AshbyAdapter
from veyra.sources.base import SourceAdapter, SourceError
from veyra.sources.greenhouse import GreenhouseAdapter
from veyra.sources.jibe import JibeAdapter
from veyra.sources.lever import LeverAdapter

GH = "https://boards-api.greenhouse.io/v1/boards/{}/jobs"
LEVER = "https://api.lever.co/v0/postings/mindtickle"
ASHBY = "https://api.ashbyhq.com/posting-api/job-board/sarvam"
ZS, AVALARA = "https://jobs.zs.com/api/jobs", "https://careers.avalara.com/api/jobs"


def greenhouse(cfg, http, clock, board: str = "pubmatic") -> GreenhouseAdapter:
    return GreenhouseAdapter(cfg.sources.sources.greenhouse, company(cfg, board), http, clock)


def ashby(cfg, http, clock) -> AshbyAdapter:
    return AshbyAdapter(cfg.sources.sources.ashby, company(cfg, "sarvam"), http, clock)


def lever(cfg, http, clock) -> LeverAdapter:
    return LeverAdapter(cfg.sources.sources.lever, company(cfg, "mindtickle"), http, clock)


def jibe(cfg, http, clock, company_id: str = "zs", **overrides) -> JibeAdapter:
    jcfg = cfg.sources.sources.jibe.model_copy(update=overrides)
    return JibeAdapter(jcfg, company(cfg, company_id), http, clock)


def jibe_route(url: str, pages: dict[tuple[str, int], dict]) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        key = (request.url.params["location"], int(request.url.params["page"]))
        return httpx.Response(200, json=pages.get(key, {"jobs": [], "totalCount": 0}))

    return handler


# ── Greenhouse ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("board", ["pubmatic", "druva"])
@respx.mock
def test_greenhouse_parses_recording(board: str, cfg, http, clock) -> None:
    payload = recorded("greenhouse", f"{board}_jobs")
    route = respx.get(GH.format(board)).respond(json=payload)
    adapter = greenhouse(cfg, http, clock, board)
    postings = list(adapter.list_postings())

    assert route.calls.last.request.url.params["content"] == "true"
    assert len(postings) == len(payload["jobs"]) and adapter.errors == 0
    for p, job in zip(postings, payload["jobs"], strict=True):
        assert p.source == f"greenhouse:{board}" and p.company_id == board
        assert p.source_job_id == str(job["id"]) and p.url == job["absolute_url"]
        assert p.published_at == parse_iso(job["first_published"]).at  # never updated_at
        assert p.published_precision == DatePrecision.EXACT
        assert p.description_text and "&lt;" not in p.description_text and "<p>" not in p.description_text
        assert p.locations_raw
    offices = [
        p
        for p, j in zip(postings, payload["jobs"], strict=True)
        if any(o.get("location") for o in j["offices"])
    ]
    assert all("," in loc for p in offices for loc in p.locations_raw)  # full "City, State, Country"


def test_greenhouse_falls_back_to_location_name(cfg, http, clock) -> None:
    job = copy.deepcopy(recorded("greenhouse", "pubmatic_jobs")["jobs"][0])
    job["offices"], job["location"] = [{"location": None}], {"name": "Pune, IN; Remote"}
    with respx.mock:
        respx.get(GH.format("pubmatic")).respond(json={"jobs": [job], "meta": {"total": 1}})
        (p,) = greenhouse(cfg, http, clock).list_postings()
    assert p.locations_raw == ("Pune, IN; Remote",)


# ── Lever ─────────────────────────────────────────────────────────────────────


@respx.mock
def test_lever_parses_recording(cfg, http, clock) -> None:
    payload = recorded("lever", "mindtickle_postings")
    respx.get(LEVER).respond(json=payload)
    adapter = lever(cfg, http, clock)
    postings = list(adapter.list_postings())
    assert len(postings) == len(payload) and adapter.errors == 0
    for p, raw in zip(postings, payload, strict=True):
        assert p.title == raw["text"] and p.url == raw["hostedUrl"] and p.apply_url == raw["applyUrl"]
        assert p.published_precision == DatePrecision.EXACT and p.published_at.year >= 2024
        assert raw["categories"]["location"] in p.locations_raw
        for loc in raw["categories"].get("allLocations") or ():
            assert loc in p.locations_raw
        for section in raw["lists"]:
            assert section["text"].strip() in p.description_text
        assert p.salary_raw is None  # not in the recording
    assert {p.employment_type for p in postings} <= {"full_time", None}


def test_lever_maps_salary_range_and_remote(cfg, http, clock) -> None:
    item = copy.deepcopy(recorded("lever", "mindtickle_postings")[0])
    item["salaryRange"] = {"min": 800000, "max": 1200000, "currency": "INR", "interval": "per-year-salary"}
    item["workplaceType"], item["categories"]["commitment"] = "remote", "Intern"
    with respx.mock:
        respx.get(LEVER).respond(json=[item])
        (p,) = lever(cfg, http, clock).list_postings()
    assert (p.salary_raw.min, p.salary_raw.max, p.salary_raw.currency, p.salary_raw.period) == (
        800000, 1200000, "INR", "year")  # fmt: skip
    assert (p.remote_hint, p.employment_type) == ("remote", "intern")


# ── Jibe ──────────────────────────────────────────────────────────────────────


@respx.mock
def test_jibe_parses_recordings_and_dedupes_queries(cfg, http, clock) -> None:
    pune, india = recorded("jibe", "zs_pune_p1"), recorded("jibe", "zs_india_p1")
    pune["totalCount"], india["totalCount"] = len(pune["jobs"]), len(india["jobs"])
    respx.get(ZS).mock(side_effect=jibe_route(ZS, {("Pune", 1): pune, ("India", 1): india}))
    adapter = jibe(cfg, http, clock)
    postings = list(adapter.list_postings())

    expected = {j["data"]["req_id"] for j in pune["jobs"] + india["jobs"]}
    assert sorted(p.source_job_id for p in postings) == sorted(expected) and adapter.errors == 0
    by_id = {p.source_job_id: p for p in postings}
    for item in pune["jobs"] + india["jobs"]:
        d, p = item["data"], by_id[item["data"]["req_id"]]
        assert p.url == f"https://jobs.zs.com/jobs/{d['slug']}?lang=en-us"
        assert p.published_at == parse_iso(d["posted_date"]).at
        assert p.locations_raw[0].startswith(d["city"] or d["location_name"])
        assert len(p.locations_raw) == 1 + len(
            {a["city"] for a in d.get("additional_locations") or ()} - {d["city"]}
        )
        assert d["description"][:40] in p.description_text


@respx.mock
def test_jibe_paginates_and_handles_tenants_that_ignore_location(cfg, http, clock) -> None:
    p1, p2 = recorded("jibe", "avalara_india_p1"), recorded("jibe", "avalara_india_p2")
    limit = len(p1["jobs"])
    for page in (p1, p2):
        page["totalCount"] = limit + len(p2["jobs"])
    pages = {(q, n): page for q in ("Pune", "India") for n, page in ((1, p1), (2, p2))}  # same set for both
    route = respx.get(AVALARA).mock(side_effect=jibe_route(AVALARA, pages))
    postings = list(jibe(cfg, http, clock, "avalara", page_limit=limit).list_postings())

    assert len(postings) == limit + len(p2["jobs"])  # each job once
    assert [int(c.request.url.params["page"]) for c in route.calls] == [1, 2, 1, 2]
    assert {p.source for p in postings} == {"jibe:avalara"}


@respx.mock
def test_jibe_stops_at_max_pages(cfg, http, clock) -> None:
    page = recorded("jibe", "zs_pune_p1")
    page["totalCount"] = 10_000

    def handler(request: httpx.Request) -> httpx.Response:
        q, n = request.url.params["location"], int(request.url.params["page"])
        body = copy.deepcopy(page)
        for i, item in enumerate(body["jobs"]):
            item["data"]["req_id"] = item["data"]["slug"] = f"{q}-{n}-{i}"
        return httpx.Response(200, json=body)

    respx.get(ZS).mock(side_effect=handler)
    adapter = jibe(cfg, http, clock, max_pages=2)
    postings = list(adapter.list_postings())
    assert len(postings) == 2 * 2 * len(page["jobs"])  # 2 queries × 2 pages
    assert any("max_pages=2" in n for n in adapter.notes)


# ── Ashby ─────────────────────────────────────────────────────────────────────


@respx.mock
def test_ashby_parses_recording(cfg, http, clock) -> None:
    payload = recorded("ashby", "sarvam_jobs")
    route = respx.get(ASHBY).respond(json=payload)
    adapter = ashby(cfg, http, clock)
    postings = list(adapter.list_postings())

    assert route.calls.last.request.url.params["includeCompensation"] == "true"
    assert len(postings) == len(payload["jobs"]) and adapter.errors == 0
    for p, job in zip(postings, payload["jobs"], strict=True):
        assert p.source == "ashby:sarvam" and p.company_id == "sarvam"
        assert p.source_job_id == job["id"] and p.url == job["jobUrl"] and p.apply_url == job["applyUrl"]
        assert p.published_at == parse_iso(job["publishedAt"]).at
        assert p.published_precision == DatePrecision.EXACT
        assert p.description_text and not p.description_is_partial
        assert all(loc.endswith("India") for loc in p.locations_raw)
    by_title = {p.title: p for p in postings}
    assert by_title["Solution Architect"].locations_raw == ("Delhi, India", "Mumbai, Maharashtra, India")
    assert by_title["Marketing Intern"].employment_type == "intern"


@respx.mock
def test_ashby_maps_salary_and_remote(cfg, http, clock) -> None:
    job = copy.deepcopy(recorded("ashby", "sarvam_jobs")["jobs"][0])
    job["isRemote"] = True
    job["compensation"]["summaryComponents"] = [
        {"compensationType": "EquityPercentage", "minValue": 0.1, "maxValue": 0.2},
        {"compensationType": "Salary", "interval": "1 YEAR", "currencyCode": "INR",
         "minValue": 1200000, "maxValue": 1800000},
    ]  # fmt: skip
    respx.get(ASHBY).respond(json={"jobs": [job], "apiVersion": "1"})
    (p,) = ashby(cfg, http, clock).list_postings()
    assert p.remote_hint == "remote"
    assert p.salary_raw is not None
    assert (p.salary_raw.min, p.salary_raw.max, p.salary_raw.currency, p.salary_raw.period) == (
        1200000,
        1800000,
        "INR",
        "year",
    )


# ── shared contract: empty page, malformed item, HTTP errors ──────────────────

CASES: list[tuple[str, Callable[..., SourceAdapter], str, Callable[[], object], object]] = [
    ("greenhouse", greenhouse, GH.format("pubmatic"), lambda: recorded("greenhouse", "pubmatic_jobs"),
     {"jobs": [], "meta": {"total": 0}}),
    ("lever", lever, LEVER, lambda: recorded("lever", "mindtickle_postings"), []),
    ("ashby", ashby, ASHBY, lambda: recorded("ashby", "sarvam_jobs"), {"jobs": [], "apiVersion": "1"}),
    ("jibe", jibe, ZS, lambda: recorded("jibe", "zs_pune_p1"), {"jobs": [], "totalCount": 0}),
]  # fmt: skip
IDS = [c[0] for c in CASES]


@pytest.mark.parametrize(("kind", "make", "url", "load", "empty"), CASES, ids=IDS)
@respx.mock
def test_empty_page(kind, make, url, load, empty, cfg, http, clock) -> None:
    respx.get(url).respond(json=empty)
    adapter = make(cfg, http, clock)
    assert list(adapter.list_postings()) == [] and adapter.errors == 0


def _break_first_item(kind: str, payload):
    if kind in ("greenhouse", "ashby"):
        del payload["jobs"][0]["title"]
    elif kind == "lever":
        payload[0]["hostedUrl"] = None
        del payload[0]["text"]
    else:
        del payload["jobs"][0]["data"]["title"]
        payload["totalCount"] = len(payload["jobs"])
    return payload


@pytest.mark.parametrize(("kind", "make", "url", "load", "empty"), CASES, ids=IDS)
@respx.mock
def test_malformed_item_is_skipped_and_counted(kind, make, url, load, empty, cfg, http, clock) -> None:
    payload = _break_first_item(kind, load())
    respx.get(url).respond(json=payload)
    adapter = make(cfg, http, clock)
    postings = list(adapter.list_postings())
    items = payload if kind == "lever" else payload["jobs"]
    assert adapter.errors >= 1 and adapter.notes
    assert len(postings) == len(items) - 1 if kind != "jibe" else len(postings) >= len(items) - 1


@pytest.mark.parametrize("status", [429, 500])
@pytest.mark.parametrize(("kind", "make", "url", "load", "empty"), CASES, ids=IDS)
@respx.mock
def test_http_errors_raise_source_error(
    status, kind, make, url, load, empty, cfg, http, clock, sleeps
) -> None:
    route = respx.get(url).respond(status, headers={"Retry-After": "7"} if status == 429 else {})
    with pytest.raises(SourceError, match=f"HTTP {status}"):
        list(make(cfg, http, clock).list_postings())
    assert route.call_count == cfg.sources.http.max_retries + 1
    if status == 429:
        assert 7.0 in sleeps  # Retry-After honoured


@pytest.mark.parametrize(("kind", "make", "url", "load", "empty"), CASES, ids=IDS)
@respx.mock
def test_unexpected_envelope_is_a_source_error(kind, make, url, load, empty, cfg, http, clock) -> None:
    respx.get(url).respond(json={"unexpected": True} if kind == "lever" else [])
    with pytest.raises(SourceError, match="unexpected payload"):
        list(make(cfg, http, clock).list_postings())


def test_adapter_names(cfg: VeyraConfig, http, clock) -> None:
    assert greenhouse(cfg, http, clock).name == "greenhouse:pubmatic"
    assert lever(cfg, http, clock).name == "lever:mindtickle"
    assert ashby(cfg, http, clock).name == "ashby:sarvam"
    assert jibe(cfg, http, clock, "avalara").name == "jibe:avalara"
