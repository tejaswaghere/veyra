"""Adzuna (HANDOFF §6, §14 M8): recorded response, budget never exceeded, predicted salary never shown,
App ID never stored, missing keys → skipped, dedupe against the ATS copy of the same job."""

from __future__ import annotations

import copy
import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import respx

from tests.adapters.conftest import NOW, recorded
from veyra.clock import FixedClock
from veyra.config import VeyraConfig
from veyra.dedupe import ingest, select_new
from veyra.digest.render import render_digest
from veyra.evaluate.explain import explain_record, render_full
from veyra.models import DatePrecision, RawPosting
from veyra.runner import run_sources
from veyra.sources.adzuna import AdzunaAdapter, clean_url
from veyra.sources.base import SourceError, SourceSkipped
from veyra.sources.budget import BUDGET_FILE, BudgetExhausted, CallBudget
from veyra.store.jsonl_store import JobStore

SEARCH = "https://api.adzuna.com/v1/api/jobs/in/search/"
FIXTURE = "search_machine-learning-engineer_pune_p1"


@pytest.fixture(autouse=True)
def keys(monkeypatch) -> None:
    monkeypatch.setenv("ADZUNA_APP_ID", "APPID123")
    monkeypatch.setenv("ADZUNA_APP_KEY", "KEY456")


def adapter(
    cfg: VeyraConfig, http, clock, *, state_dir=None, save=True, check: dict | None = None, **budget
) -> AdzunaAdapter:
    """The configured adapter; the experience check is off unless `check` (overrides) is given."""
    acfg = cfg.sources.sources.adzuna
    exp = acfg.experience_check.model_copy(update={"enabled": check is not None, **(check or {})})
    acfg = acfg.model_copy(update={"experience_check": exp})
    if budget:
        acfg = acfg.model_copy(update={"budget": acfg.budget.model_copy(update=budget)})
    b = CallBudget.load(acfg.budget, state_dir if save else None, read_from=state_dir)
    return AdzunaAdapter(acfg, None, http, clock, budget=b)


def page(results: list[dict], count: int | None = None) -> dict:
    return {"count": len(results) if count is None else count, "results": results}


# ── the recording ─────────────────────────────────────────────────────────────


@respx.mock
def test_parses_recording(cfg, http, clock) -> None:
    payload = recorded("adzuna", FIXTURE)
    route = respx.get(url__startswith=SEARCH).respond(json=payload)
    a = adapter(cfg, http, clock, per_day=1)  # one call only
    postings = list(a.list_postings())

    assert len(postings) == 3 and a.errors == 0 and route.call_count == 1
    params = route.calls.last.request.url.params
    assert (params["sort_by"], params["max_days_old"], params["results_per_page"]) == ("date", "2", "50")
    for p, job in zip(postings, payload["results"], strict=True):
        assert p.source == "adzuna" and p.source_job_id == job["id"] and p.company_id is None
        assert p.url == f"https://www.adzuna.in/details/{job['id']}"  # utm_* (with the App ID) dropped
        assert p.description_is_partial and p.description_text
        assert p.published_precision == DatePrecision.EXACT
    first, contract, mastercard = postings
    assert first.locations_raw == ("Deccan Gymkhana, Pune, India",)
    assert (contract.salary_raw.min, contract.salary_raw.max, contract.salary_raw.period) == (
        12000,
        15000,
        None,
    )
    assert not contract.salary_raw.is_estimated and contract.employment_type == "contract"
    assert mastercard.company_name == "Mastercard" and mastercard.employment_type is None


def test_clean_url_drops_the_app_id() -> None:
    url = "https://www.adzuna.in/details/1?utm_medium=api&utm_source=APPID123&x=1"
    assert clean_url(url) == "https://www.adzuna.in/details/1?x=1" and "APPID123" not in clean_url(url)


def test_no_app_id_ever_stored(cfg, http, clock, tmp_path: Path) -> None:
    payload = recorded("adzuna", FIXTURE)
    for job in payload["results"]:
        job["redirect_url"] = job["redirect_url"].replace("***", "APPID123")
    store = JobStore()
    with respx.mock:
        respx.get(url__startswith=SEARCH).respond(json=payload)
        for p in adapter(cfg, http, clock, per_day=1).list_postings():
            ingest(store, p, cfg, now=NOW)
    store.save(tmp_path)
    assert "APPID123" not in (tmp_path / "jobs.jsonl").read_text(encoding="utf-8")


# ── acceptance: the budget is never exceeded ──────────────────────────────────


@respx.mock
def test_budget_is_never_exceeded(cfg, http, clock, tmp_path: Path) -> None:
    route = respx.get(url__startswith=SEARCH).respond(json=page([], count=500))
    a = adapter(cfg, http, clock, state_dir=tmp_path, per_day=5)
    assert list(a.list_postings()) == []
    assert route.call_count == 5  # 24 queries wanted, 5 allowed
    assert any("budget used up" in n for n in a.notes)
    saved = json.loads((tmp_path / BUDGET_FILE).read_text(encoding="utf-8"))
    assert saved["day"] == {f"{NOW:%Y-%m-%d}": 5}

    again = adapter(cfg, http, clock, state_dir=tmp_path, per_day=5)  # same day: nothing left
    with pytest.raises(SourceSkipped, match="budget used up"):
        list(again.list_postings())
    assert route.call_count == 5

    tomorrow = adapter(cfg, http, FixedClock(NOW + timedelta(days=1)), state_dir=tmp_path, per_day=5)
    list(tomorrow.list_postings())
    assert route.call_count == 10  # a new day, a new daily allowance (week/month still counted)


def test_budget_counts_week_and_month_too(cfg, tmp_path: Path) -> None:
    limits = cfg.sources.sources.adzuna.budget.model_copy(
        update={"per_day": 10, "per_week": 12, "per_month": 12}
    )
    b = CallBudget.load(limits, tmp_path)
    for day in range(2):
        for _ in range(6 if day == 0 else 7):
            try:
                b.spend(NOW + timedelta(days=day))
            except BudgetExhausted:
                break
    assert b.used(NOW + timedelta(days=1))["week"] == 12
    with pytest.raises(BudgetExhausted):
        b.spend(NOW + timedelta(days=1))


@respx.mock
def test_failed_call_still_counts(cfg, http, clock, tmp_path: Path) -> None:
    respx.get(url__startswith=SEARCH).respond(500)
    with pytest.raises(SourceError, match="HTTP 500"):
        list(adapter(cfg, http, clock, state_dir=tmp_path).list_postings())
    assert json.loads((tmp_path / BUDGET_FILE).read_text(encoding="utf-8"))["day"] == {f"{NOW:%Y-%m-%d}": 1}


@respx.mock
def test_dry_run_budget_is_read_but_never_written(cfg, http, clock, tmp_path: Path) -> None:
    (tmp_path / BUDGET_FILE).write_text(json.dumps({"day": {f"{NOW:%Y-%m-%d}": 73}}), encoding="utf-8")
    route = respx.get(url__startswith=SEARCH).respond(json=page([], count=500))
    list(adapter(cfg, http, clock, state_dir=tmp_path, save=False).list_postings())
    assert route.call_count == 2  # 75 per day, 73 already used
    assert json.loads((tmp_path / BUDGET_FILE).read_text(encoding="utf-8"))["day"] == {f"{NOW:%Y-%m-%d}": 73}


# ── acceptance: a predicted salary is never shown or scored ───────────────────


@respx.mock
def test_predicted_salary_is_never_shown(cfg, http, clock) -> None:
    payload = recorded("adzuna", FIXTURE)
    job = copy.deepcopy(payload["results"][1])  # the AI/ML Engineer
    job.update({"salary_min": 1_000_000, "salary_max": 1_400_000, "salary_is_predicted": "1", "id": "99"})
    respx.get(url__startswith=SEARCH).respond(json=page([job]))
    (p,) = adapter(cfg, http, clock, per_day=1).list_postings()
    assert p.salary_raw.is_estimated

    store = JobStore()
    rec = ingest(store, p, cfg, now=NOW).record
    assert rec.last_eval["salary_display"] is None and rec.last_eval["pref_parts"]["salary"] == 0
    texts = [*render_digest([rec], [], cfg, now=NOW, eligible=1, attached=False),
             render_full(explain_record(rec, now=NOW))]  # fmt: skip
    for text in texts:
        assert "1,000,000" not in text and "10 LPA" not in text and "14 LPA" not in text


# ── keys, pagination, errors ──────────────────────────────────────────────────


@respx.mock
def test_missing_keys_skip_without_calling(cfg, http, clock, monkeypatch) -> None:
    monkeypatch.delenv("ADZUNA_APP_KEY")
    route = respx.get(url__startswith=SEARCH).respond(json=page([]))
    with pytest.raises(SourceSkipped, match="ADZUNA_APP_KEY"):
        list(adapter(cfg, http, clock).list_postings())
    assert not route.called


@respx.mock
def test_pages_page1_of_every_query_first_then_more(cfg, http, clock) -> None:
    seen: list[tuple[str, str, str]] = []
    template = recorded("adzuna", FIXTURE)["results"][0]

    def handler(request: httpx.Request) -> httpx.Response:
        q = request.url.params
        n = request.url.path.rsplit("/", 1)[-1]
        seen.append((q["what"], q["where"], n))
        more = q["what"] == "ai engineer" and q["where"] == "Pune"  # only this query has a second page
        job = {**template, "id": f"{len(seen)}"}
        return httpx.Response(200, json=page([job], count=60 if more else 1))

    respx.get(url__startswith=SEARCH).mock(side_effect=handler)
    list(adapter(cfg, http, clock).list_postings())
    assert len(seen) == 24 + 1
    assert all(n == "1" for *_, n in seen[:24]) and seen[24] == ("ai engineer", "Pune", "2")


@respx.mock
def test_duplicate_ids_across_queries_are_yielded_once(cfg, http, clock) -> None:
    job = recorded("adzuna", FIXTURE)["results"][0]
    respx.get(url__startswith=SEARCH).respond(json=page([job]))
    assert len(list(adapter(cfg, http, clock).list_postings())) == 1


@respx.mock
def test_malformed_item_and_unexpected_envelope(cfg, http, clock) -> None:
    payload = recorded("adzuna", FIXTURE)
    del payload["results"][0]["redirect_url"]
    respx.get(url__startswith=SEARCH).respond(json=payload)
    a = adapter(cfg, http, clock, per_day=1)
    assert len(list(a.list_postings())) == 2 and a.errors == 1

    respx.get(url__startswith=SEARCH).respond(json={"oops": True})
    with pytest.raises(SourceError, match="unexpected payload"):
        list(adapter(cfg, http, clock, per_day=1).list_postings())


@respx.mock
def test_429_is_a_source_error(cfg, http, clock) -> None:
    respx.get(url__startswith=SEARCH).respond(429)
    with pytest.raises(SourceError, match="HTTP 429"):
        list(adapter(cfg, http, clock).list_postings())


def test_errors_never_show_the_key(cfg, http, clock) -> None:
    with respx.mock:
        respx.get(url__startswith=SEARCH).respond(401)
        with pytest.raises(SourceError) as e:
            list(adapter(cfg, http, clock).list_postings())
    assert "KEY456" not in str(e.value) and "APPID123" not in str(e.value)


# ── runner: skipped status; acceptance: deduped against the ATS copy ──────────


def test_runner_reports_skipped(cfg, http, clock, monkeypatch) -> None:
    monkeypatch.delenv("ADZUNA_APP_ID")
    report = run_sources([adapter(cfg, http, clock)], JobStore(), cfg, clock=clock)
    (h,) = report.health
    assert h.status == "skipped" and "ADZUNA_APP_ID" in h.last_error and h.consecutive_failures == 0
    (message,) = render_digest([], report.health, cfg, now=NOW, eligible=0, attached=False)
    assert "adzuna skipped" in message


@respx.mock
def test_adzuna_copy_of_a_workday_job_is_linked_and_shown_once(cfg, http, clock) -> None:
    store = JobStore()
    workday = RawPosting(
        source="workday:mastercard", source_job_id="/job/Pune-India/Software-Engineer-II_R-290198",
        title="Software Engineer II", company_name="Mastercard", company_id="mastercard",
        locations_raw=("Pune, India",), url="https://mastercard.wd1.myworkdayjobs.com/CorporateCareers/job/x",
        apply_url=None, description_text="0-2 years of experience. Python, SQL, Java.",
        description_is_partial=False, published_at=NOW - timedelta(days=2), published_precision=DatePrecision.DAY,
        posted_relative_text=None, salary_raw=None, employment_type="full_time", remote_hint=None,
        requisition_id="R-290198", retrieved_at=NOW,
    )  # fmt: skip
    ats = ingest(store, workday, cfg, now=NOW).record

    job = recorded("adzuna", FIXTURE)["results"][2]  # Mastercard "Software Engineer II", Pune
    respx.get(url__startswith=SEARCH).respond(json=page([job]))
    (p,) = adapter(cfg, http, clock, per_day=1).list_postings()
    linked = ingest(store, p, cfg, now=NOW).record
    assert linked.company_id == "mastercard"  # alias resolved from "Mastercard"
    assert linked.probable_duplicate_of == ats.veyra_id
    shown = select_new(store).shown
    if shown:  # the pair appears at most once, with the direct Workday link
        assert [r.veyra_id for r in shown if r.veyra_id in (ats.veyra_id, linked.veyra_id)] == [ats.veyra_id]


# ── experience check: "N years" phrase searches over the full ads ─────────────


def _check_handler(template: dict, phrase_hits: dict[str, list[str]], *, phrase_count: int | None = None):
    """Role queries return jobs 1 and 2 (Pune) and 3 (Mumbai), all it-jobs; a phrase search returns the ids in
    `phrase_hits["N years"]`. Every request is logged."""
    log: list[dict[str, str]] = []
    role = {"Pune": ["1", "2"], "Mumbai": ["3"]}

    def handler(request: httpx.Request) -> httpx.Response:
        q = dict(request.url.params)
        q["page"] = request.url.path.rsplit("/", 1)[-1]
        log.append(q)
        if "what_phrase" in q:
            ids = phrase_hits.get(q["what_phrase"], [])
            count = len(ids) if phrase_count is None else phrase_count
        else:
            ids = role.get(q["where"], []) if q["what"] == "machine learning engineer" else []
            count = len(ids)
        jobs = [{**template, "id": i, "category": {"tag": "it-jobs"}} for i in ids]
        return httpx.Response(200, json=page(jobs, count=count))

    return handler, log


@respx.mock
def test_student_pilot_reserves_checks_inside_daily_budget(cfg, http, clock):
    template = recorded("adzuna", FIXTURE)["results"][0]
    handler, log = _check_handler(template, {"3 years": ["1"]})
    respx.get(url__startswith=SEARCH).mock(side_effect=handler)
    a = adapter(cfg, http, clock, check={"years": [3]}, per_day=3)
    a.cfg = a.cfg.model_copy(update={"verification_reserve": 2})
    postings = list(a.list_postings())
    assert postings[0].extra["full_ad_years"] == 3
    assert len(log) <= 3 and "what_phrase" in log[1]
    assert sum("what" in q for q in log) == 1


@respx.mock
def test_experience_check_tags_jobs_with_the_smallest_phrase(cfg, http, clock) -> None:
    template = recorded("adzuna", FIXTURE)["results"][0]
    handler, log = _check_handler(template, {"3 years": ["2", "99"], "5 years": ["1", "2"]})
    respx.get(url__startswith=SEARCH).mock(side_effect=handler)
    a = adapter(cfg, http, clock, check={"years": [3, 5]})
    years = {p.source_job_id: p.extra.get("full_ad_years") for p in a.list_postings()}

    assert years == {"1": 5, "2": 3, "3": None}  # 99 was not one of ours
    phrase = [q for q in log if "what_phrase" in q]
    assert {(q["what_phrase"], q["where"], q["category"]) for q in phrase} == {
        (f"{n} years", city, "it-jobs") for n in (3, 5) for city in ("Pune", "Mumbai")
    }
    assert all("what" not in q for q in phrase) and not a.notes


@respx.mock
def test_experience_check_respects_max_calls_and_pages(cfg, http, clock) -> None:
    template = recorded("adzuna", FIXTURE)["results"][0]
    handler, log = _check_handler(template, {"3 years": ["1"]}, phrase_count=500)  # endless pages
    respx.get(url__startswith=SEARCH).mock(side_effect=handler)
    a = adapter(cfg, http, clock, check={"years": [3, 5], "max_pages_per_phrase": 2, "max_calls": 3})
    list(a.list_postings())
    phrase = [(q["what_phrase"], q["where"], q["page"]) for q in log if "what_phrase" in q]
    assert phrase == [("3 years", "Pune", "1"), ("3 years", "Pune", "2"), ("3 years", "Mumbai", "1")]
    assert any("experience check stopped at '3 years' (3 calls)" in n for n in a.notes)


@respx.mock
def test_experience_check_failure_keeps_the_listed_jobs(cfg, http, clock) -> None:
    template = recorded("adzuna", FIXTURE)["results"][0]
    handler, _ = _check_handler(template, {})

    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500) if "what_phrase" in request.url.params else handler(request)

    respx.get(url__startswith=SEARCH).mock(side_effect=failing)
    a = adapter(cfg, http, clock, check={"years": [3]})
    assert sorted(p.source_job_id for p in a.list_postings()) == ["1", "2", "3"]
    assert a.errors == 1 and any("experience check failed" in n for n in a.notes)


def test_full_ad_years_sends_a_silent_snippet_to_review(cfg) -> None:
    from veyra.evaluate.pipeline import process

    base = dict(
        source="adzuna", source_job_id="1", title="Machine Learning Engineer", company_name="Acme",
        company_id=None, locations_raw=("Pune, India",), url="https://www.adzuna.in/details/1", apply_url=None,
        description_text="We build ML systems with Python, SQL and machine learning…", description_is_partial=True,
        published_at=NOW, published_precision=DatePrecision.EXACT, posted_relative_text=None, salary_raw=None,
        employment_type=None, remote_hint=None, requisition_id=None, retrieved_at=NOW,
    )  # fmt: skip
    plain = process(RawPosting(**base), cfg, now=NOW).evaluation
    flagged = process(RawPosting(**base, extra={"full_ad_years": 5}), cfg, now=NOW).evaluation
    assert plain.decision.value == "accept" and plain.band.value == "good"
    assert flagged.decision.value == "review" and "EXPERIENCE_IN_FULL_AD" in flagged.reasons

    fresher = {**base, "description_text": "Freshers welcome! Python, SQL, machine learning…"}
    assert (
        "EXPERIENCE_IN_FULL_AD"
        not in process(RawPosting(**fresher, extra={"full_ad_years": 5}), cfg, now=NOW).evaluation.reasons
    )
    stated = {**base, "description_text": "0-1 years. Python, SQL, machine learning…"}
    assert (
        "EXPERIENCE_IN_FULL_AD"
        not in process(RawPosting(**stated, extra={"full_ad_years": 5}), cfg, now=NOW).evaluation.reasons
    )
