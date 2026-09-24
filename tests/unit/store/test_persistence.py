"""HANDOFF §13 'Persistence' + §10 layers + A1 (stored last_eval, explain by id) + A2 (JD archive)."""

from __future__ import annotations

import gzip
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from tests.unit.config.conftest import CONFIG_DIR
from veyra.cli import main
from veyra.config import VeyraConfig, load_config
from veyra.dedupe import backlog, identity_key, ingest, make_veyra_id, select_new
from veyra.evaluate.explain import evaluation_fixtures, explain_record, load_fixture, render_full
from veyra.models import DatePrecision, RawPosting
from veyra.normalize.posting import normalize_posting
from veyra.store.jsonl_store import (
    JOBS_FILE,
    JobStore,
    append_run,
    archive_path,
    archive_stale,
    deliver,
    find_archived,
    infer_closures,
    jd_path,
    load_jd,
    read_jd_day,
    record_from_dict,
    record_to_dict,
    write_jd_day,
)

NOW = datetime(2026, 9, 24, 1, 47, tzinfo=UTC)
GOLDEN = Path(__file__).resolve().parents[2] / "fixtures" / "jobs"
JD = "Freshers welcome. Python, SQL, machine learning, pandas, numpy."


@pytest.fixture(scope="module")
def cfg() -> VeyraConfig:
    return load_config(CONFIG_DIR)


def posting(n: int = 1, **kw) -> RawPosting:
    base = dict(
        source="workday:redhat", source_job_id=f"/job/Pune/ML-Engineer_R-10{n:02d}", title="Machine Learning Engineer",
        company_name="Red Hat", company_id="redhat", locations_raw=("Pune",),
        url=f"https://redhat.wd5.myworkdayjobs.com/en-US/jobs/job/Pune/ML-Engineer_R-10{n:02d}", apply_url=None,
        description_text=JD, description_is_partial=False, published_at=NOW - timedelta(hours=2),
        published_precision=DatePrecision.EXACT, posted_relative_text=None, salary_raw=None,
        employment_type=None, remote_hint=None, requisition_id=f"R-10{n:02d}", retrieved_at=NOW,
    )  # fmt: skip
    base.update(kw)
    return RawPosting(**base)


@pytest.fixture
def golden_store(cfg: VeyraConfig) -> JobStore:
    """Every single-posting golden case ingested: all decisions, bands, flags and salary kinds."""
    store = JobStore()
    for path in evaluation_fixtures(GOLDEN):
        fx = load_fixture(path)
        ingest(store, fx.raw, cfg, now=fx.now)
    return store


# ── round trip, stable sort ───────────────────────────────────────────────────


def test_round_trip_equality(golden_store: JobStore, tmp_path: Path) -> None:
    assert len(golden_store) == 29
    golden_store.save(tmp_path)
    loaded = JobStore.load(tmp_path)
    assert loaded.records == golden_store.records
    first = (tmp_path / JOBS_FILE).read_bytes()
    loaded.save(tmp_path)
    assert (tmp_path / JOBS_FILE).read_bytes() == first


def test_last_eval_fields_survive_the_round_trip(golden_store: JobStore) -> None:
    for rec in golden_store:
        back = record_from_dict(json.loads(json.dumps(record_to_dict(rec))))
        assert back.last_eval == rec.last_eval
        assert {"fit_parts", "pref_parts", "exp", "config_hash", "evaluated_at"} <= set(back.last_eval)


def test_stable_sort_regardless_of_insertion_order(golden_store: JobStore, tmp_path: Path) -> None:
    golden_store.save(tmp_path / "a")
    reversed_store = JobStore(records=dict(reversed(list(golden_store.records.items()))))
    reversed_store.save(tmp_path / "b")
    a = (tmp_path / "a" / JOBS_FILE).read_bytes()
    assert a == (tmp_path / "b" / JOBS_FILE).read_bytes()
    lines = a.decode("utf-8").splitlines()
    ids = [json.loads(line)["veyra_id"] for line in lines]
    assert ids == sorted(ids)
    for line in lines:
        assert list(json.loads(line)) == sorted(json.loads(line))  # keys sorted
    assert '"first_seen_at":"2026-09-24T01:47:00+00:00"' in lines[0]  # UTC ISO-8601


def test_no_full_descriptions_in_jobs_jsonl(golden_store: JobStore, tmp_path: Path) -> None:
    golden_store.save(tmp_path)
    text = (tmp_path / JOBS_FILE).read_text(encoding="utf-8")
    assert "Freshers welcome to join our ML team in Pune" not in text
    assert all(r.description_hash is None or len(r.description_hash) == 16 for r in golden_store)


def test_load_missing_state_is_empty(tmp_path: Path) -> None:
    assert len(JobStore.load(tmp_path / "nothing-here")) == 0


# ── veyra_id + dedupe layers ──────────────────────────────────────────────────


def test_veyra_id_shape_and_identity_priority(cfg: VeyraConfig) -> None:
    job = normalize_posting(posting(), cfg)
    assert identity_key(job) == "redhat|R-1001"
    assert make_veyra_id("redhat|R-1001").startswith("vy_") and len(make_veyra_id("x")) == 13
    no_req = normalize_posting(posting(requisition_id=None), cfg)
    assert identity_key(no_req) == no_req.canonical_url


def test_layer_1_same_source_key_updates_last_seen(cfg: VeyraConfig) -> None:
    store = JobStore()
    first = ingest(store, posting(), cfg, now=NOW)
    later = NOW + timedelta(days=1)
    again = ingest(
        store, posting(url="https://redhat.wd5.myworkdayjobs.com/jobs/job/Pune/renamed"), cfg, now=later
    )
    assert (again.created, again.layer, len(store)) == (False, "source", 1)
    assert again.record.veyra_id == first.record.veyra_id  # identity fixed at creation
    assert again.record.last_seen_at == later and again.record.first_seen_at == NOW


def test_layer_2_canonical_url(cfg: VeyraConfig) -> None:
    store = JobStore()
    ingest(store, posting(requisition_id=None), cfg, now=NOW)
    other = posting(
        source="adzuna", source_job_id="adz-1", company_id=None, requisition_id=None,
        url="https://redhat.wd5.myworkdayjobs.com/jobs/job/Pune/ML-Engineer_R-1001/apply?utm_source=adzuna",
    )  # fmt: skip
    got = ingest(store, other, cfg, now=NOW)
    assert (got.layer, len(store), len(got.record.sources)) == ("url", 1, 2)


def test_layer_3_requisition_strips_workday_repost_suffix(cfg: VeyraConfig) -> None:
    store = JobStore()
    ingest(store, posting(), cfg, now=NOW)
    repost = posting(source_job_id="/job/Pune/ML-Engineer_R-1001-2", url="https://redhat.wd5.myworkdayjobs.com/x-2",
                     requisition_id="R-1001-2")  # fmt: skip
    got = ingest(store, repost, cfg, now=NOW)
    assert (got.layer, len(store)) == ("req", 1)


def test_layer_4_requires_all_conditions(cfg: VeyraConfig) -> None:
    def email(**kw) -> RawPosting:
        base = dict(source="email:linkedin", source_job_id="400", company_id=None, requisition_id=None,
                    url="https://www.linkedin.com/jobs/view/400/", description_text=None)  # fmt: skip
        base.update(kw)
        return posting(**base)

    store = JobStore()
    ats = ingest(store, posting(), cfg, now=NOW).record
    assert ingest(store, email(), cfg, now=NOW).record.probable_duplicate_of == ats.veyra_id
    far = email(source_job_id="401", url="https://www.linkedin.com/jobs/view/401/",
                published_at=NOW - timedelta(days=9))  # fmt: skip
    assert ingest(store, far, cfg, now=NOW).record.probable_duplicate_of is None
    elsewhere = email(
        source_job_id="402", url="https://www.linkedin.com/jobs/view/402/", locations_raw=("Mumbai",)
    )
    assert ingest(store, elsewhere, cfg, now=NOW).record.probable_duplicate_of is None
    other_title = email(
        source_job_id="403", url="https://www.linkedin.com/jobs/view/403/", title="Data Analyst"
    )
    assert ingest(store, other_title, cfg, now=NOW).record.probable_duplicate_of is None
    conflicting = email(
        source="adzuna", source_job_id="a1", url="https://adzuna.in/1", requisition_id="R-9999"
    )
    assert ingest(store, conflicting, cfg, now=NOW).record.probable_duplicate_of is None


def test_same_source_kind_never_linked_by_title(cfg: VeyraConfig) -> None:
    store = JobStore()
    ingest(store, posting(1), cfg, now=NOW)
    got = ingest(store, posting(2, source="workday:redhat"), cfg, now=NOW)
    assert got.created and got.record.probable_duplicate_of is None and len(store) == 2


def test_jd_less_sighting_keeps_the_full_evaluation(cfg: VeyraConfig) -> None:
    store = JobStore()
    rec = ingest(store, posting(), cfg, now=NOW).record
    skills_before = rec.last_eval["skills_matched"]
    ingest(store, posting(description_text=None), cfg, now=NOW + timedelta(hours=1))
    assert rec.last_eval["skills_matched"] == skills_before and "no_jd" not in rec.last_eval["flags"]


# ── closure inference ─────────────────────────────────────────────────────────


def test_closure_only_for_full_ok_runs(cfg: VeyraConfig) -> None:
    store = JobStore()
    rec = ingest(store, posting(), cfg, now=NOW).record
    for _ in range(5):  # the source failed, was partial, or is search-mode: never implies a closure
        infer_closures(store, full_ok_sources=[], seen=[])
    assert (rec.status, rec.missing_full_runs) == ("open", 0)

    infer_closures(store, full_ok_sources=["workday:redhat"], seen=[rec.veyra_id])
    assert rec.missing_full_runs == 0
    for expected in (1, 2):
        infer_closures(store, full_ok_sources=["workday:redhat"], seen=[])
        assert (rec.status, rec.missing_full_runs) == ("open", expected)
    assert infer_closures(store, full_ok_sources=["workday:redhat"], seen=[]) == [rec.veyra_id]
    assert rec.status == "closed_suspected"

    ingest(store, posting(), cfg, now=NOW + timedelta(days=3))  # reappears
    assert (rec.status, rec.missing_full_runs) == ("open", 0)


def test_closed_jobs_are_not_selected(cfg: VeyraConfig) -> None:
    store = JobStore()
    rec = ingest(store, posting(), cfg, now=NOW).record
    rec.status = "closed_suspected"
    assert select_new(store).shown == []


# ── archive ───────────────────────────────────────────────────────────────────


def test_archive_moves_records_older_than_60_days(cfg: VeyraConfig, tmp_path: Path) -> None:
    store = JobStore()
    old = ingest(store, posting(1), cfg, now=NOW - timedelta(days=61)).record
    recent = ingest(store, posting(2), cfg, now=NOW - timedelta(days=59)).record
    assert archive_stale(store, tmp_path, now=NOW) == [old.veyra_id]
    store.save(tmp_path)

    assert list(JobStore.load(tmp_path).records) == [recent.veyra_id]
    path = archive_path(tmp_path, old.last_seen_at)
    assert path.name == "2026-07.jsonl"
    assert find_archived(tmp_path, old.veyra_id) == old
    assert store.by_source_key.get((old.sources[0].source, old.sources[0].source_job_id)) is None

    # a crash before jobs.jsonl was saved → the next run archives the same record again: no duplicate line
    again = JobStore(records={old.veyra_id: old})
    archive_stale(again, tmp_path, now=NOW)
    assert len(path.read_text(encoding="utf-8").splitlines()) == 1


# ── notification ordering + baseline ──────────────────────────────────────────


def test_notified_at_stays_unset_when_send_fails(cfg: VeyraConfig, tmp_path: Path) -> None:
    store = JobStore()
    ingest(store, posting(), cfg, now=NOW)
    selection = select_new(store)
    assert len(selection.shown) == 1

    def telegram_down() -> None:
        raise ConnectionError("telegram unreachable")

    assert deliver(selection.to_mark, telegram_down, now=NOW) is False
    store.save(tmp_path)  # state is still saved
    reloaded = JobStore.load(tmp_path)
    assert all(r.notified_at is None for r in reloaded)
    assert len(select_new(reloaded).shown) == 1  # retried next day

    assert deliver(select_new(reloaded).to_mark, lambda: None, now=NOW) is True
    assert select_new(reloaded).shown == []


def test_rejected_and_below_band_jobs_are_never_selected(golden_store: JobStore) -> None:
    bands = {r.last_eval["band"] for r in select_new(golden_store).shown}
    assert bands <= {"strong", "good", "review"}
    assert all(r.last_eval["decision"] != "reject" for r in select_new(golden_store).shown)


def test_baseline_marks_everything_notified(cfg: VeyraConfig) -> None:
    store = JobStore()
    for n in range(1, 13):
        ingest(store, posting(n), cfg, now=NOW, baseline=True)
    assert all(r.baseline and r.notified_at == NOW for r in store)
    assert select_new(store).shown == []
    top = backlog(store)
    assert len(top) == 10 and all(r.last_eval["band"] in ("strong", "good") for r in top)
    # the next normal run: a new job is new, the baseline ones stay notified
    ingest(store, posting(20), cfg, now=NOW + timedelta(days=1))
    assert [r.req_ids for r in select_new(store).shown] == [["R-1020"]]


def test_append_run(tmp_path: Path) -> None:
    append_run(tmp_path, {"run_at": "2026-09-24T01:47:00+00:00", "new": 3})
    append_run(tmp_path, {"new": 0, "run_at": "2026-09-25T01:47:00+00:00"})
    lines = (tmp_path / "runs.jsonl").read_text(encoding="utf-8").splitlines()
    assert lines == [
        '{"new":3,"run_at":"2026-09-24T01:47:00+00:00"}',
        '{"new":0,"run_at":"2026-09-25T01:47:00+00:00"}',
    ]


# ── A1: explain a stored job by veyra_id / URL, without its JD ───────────────


def test_cli_explains_a_stored_record_without_jd(cfg: VeyraConfig, tmp_path: Path, capsys) -> None:
    fx = load_fixture(GOLDEN / "17_associate_engineer_no_jd.yaml")
    store = JobStore()
    rec = ingest(store, fx.raw, cfg, now=fx.now).record
    store.save(tmp_path)

    assert main(["--config-dir", str(CONFIG_DIR), "explain", rec.veyra_id, "--state-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "decision  REVIEW · band REVIEW · fit 57" in out
    assert "? AMBIGUOUS_ROLE" in out
    assert f"config {cfg.config_hash}" in out

    assert main(["explain", fx.raw.url + "?utm_source=x", "--state-dir", str(tmp_path)]) == 0
    assert rec.veyra_id in capsys.readouterr().out


def test_cli_explains_an_archived_record(cfg: VeyraConfig, tmp_path: Path, capsys) -> None:
    store = JobStore()
    rec = ingest(store, posting(), cfg, now=NOW - timedelta(days=90)).record
    archive_stale(store, tmp_path, now=NOW)
    store.save(tmp_path)
    assert main(["explain", rec.veyra_id, "--state-dir", str(tmp_path)]) == 0
    assert "Machine Learning Engineer — Red Hat" in capsys.readouterr().out


def test_stored_explanation_matches_the_quoted_evidence(cfg: VeyraConfig) -> None:
    fx = load_fixture(GOLDEN / "03_bangalore_ml_1to3.yaml")
    store = JobStore()
    rec = ingest(store, fx.raw, cfg, now=fx.now).record
    stored = record_from_dict(json.loads(json.dumps(record_to_dict(rec))))
    text = render_full(explain_record(stored, now=fx.now + timedelta(days=1)))
    assert "“We need 1–3 years of experience.”" in text
    assert "△ also asks for: PyTorch" in text
    assert "posted 2d ago" in text


# ── A2: write-once daily JD archive ───────────────────────────────────────────


def test_ingest_returns_jd_only_for_new_accept_or_review_jds(cfg: VeyraConfig) -> None:
    store = JobStore()
    assert ingest(store, posting(), cfg, now=NOW).jd_text == JD
    assert ingest(store, posting(), cfg, now=NOW + timedelta(days=1)).jd_text is None  # unchanged JD
    changed = ingest(store, posting(description_text=JD + " Docker."), cfg, now=NOW + timedelta(days=2))
    assert changed.jd_text == JD + " Docker."
    senior = posting(3, title="Senior Machine Learning Engineer")
    assert ingest(store, senior, cfg, now=NOW).jd_text is None  # rejected
    assert ingest(store, posting(4, description_text=None), cfg, now=NOW).jd_text is None  # no JD


def test_jd_day_file_is_written_once(tmp_path: Path) -> None:
    day1, day2 = date(2026, 9, 24), date(2026, 9, 25)
    assert write_jd_day(tmp_path, day1, {"vy_b": "second", "vy_a": "first"}) is True
    path1 = jd_path(tmp_path, day1)
    assert path1.name == "2026-09-24.jsonl.gz"
    first_bytes, first_mtime = path1.read_bytes(), path1.stat().st_mtime_ns

    # re-running the same day with nothing new leaves the file untouched
    assert write_jd_day(tmp_path, day1, {"vy_a": "first", "vy_b": "changed text is ignored"}) is False
    assert (path1.read_bytes(), path1.stat().st_mtime_ns) == (first_bytes, first_mtime)

    # the next day gets its own file; the older file is never rewritten
    assert write_jd_day(tmp_path, day2, {"vy_a": "first, edited", "vy_c": "third"}) is True
    assert (path1.read_bytes(), path1.stat().st_mtime_ns) == (first_bytes, first_mtime)

    # a same-day re-run that found a new job adds only that id; existing texts win
    assert write_jd_day(tmp_path, day2, {"vy_c": "ignored", "vy_d": "fourth"}) is True
    assert read_jd_day(jd_path(tmp_path, day2)) == {
        "vy_a": "first, edited",
        "vy_c": "third",
        "vy_d": "fourth",
    }


def test_jd_files_are_deterministic_sorted_gzip_jsonl(tmp_path: Path) -> None:
    write_jd_day(tmp_path / "a", date(2026, 9, 24), {"vy_b": "B", "vy_a": "A ₹"})
    write_jd_day(tmp_path / "b", date(2026, 9, 24), {"vy_a": "A ₹", "vy_b": "B"})
    a = jd_path(tmp_path / "a", date(2026, 9, 24)).read_bytes()
    assert a == jd_path(tmp_path / "b", date(2026, 9, 24)).read_bytes()
    lines = gzip.decompress(a).decode("utf-8").splitlines()
    assert [json.loads(line) for line in lines] == [
        {"text": "A ₹", "veyra_id": "vy_a"},
        {"text": "B", "veyra_id": "vy_b"},
    ]


def test_load_jd_returns_the_latest_text(tmp_path: Path) -> None:
    write_jd_day(tmp_path, date(2026, 9, 24), {"vy_a": "old", "vy_b": "only once"})
    write_jd_day(tmp_path, date(2026, 9, 26), {"vy_a": "new"})
    assert load_jd(tmp_path, "vy_a") == "new"
    assert load_jd(tmp_path, "vy_b") == "only once"
    assert load_jd(tmp_path, "vy_missing") is None
    assert load_jd(tmp_path / "no-jd-dir", "vy_a") is None
