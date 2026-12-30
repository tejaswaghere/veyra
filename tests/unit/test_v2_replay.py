"""Offline evaluation contracts and known V1 failures. No Git history needed."""

import json
from dataclasses import replace

import pytest

from v2_replay import load_labels, metrics, source_summary
from veyra.config import load_config
from veyra.dedupe import ingest, select_new
from veyra.evaluate.explain import FIXTURE_NOW, posting_from_dict
from veyra.evaluate.pipeline import process
from veyra.runner import RunReport, compose
from veyra.store.jsonl_store import JobStore, deliver


@pytest.fixture(scope="module")
def cfg():
    return load_config("config")


def raw(title, description):
    return posting_from_dict({"title": title, "description": description}, stem="audit", now=FIXTURE_NOW)


# Characterize production until a shadow evaluator is ready. Each case names its intended V2 disposition.
@pytest.mark.parametrize(
    ("title", "description", "band", "fit", "minimum"),
    [
        pytest.param("AI Engineer", None, "good", 76, None, id="discovery-only"),
        pytest.param(
            "AI Engineer",
            "4 years of professional experience required. 1 year of Python required.",
            "good",
            66,
            1,
            id="block-independent-minima",
        ),
        pytest.param(
            "AI Engineer",
            "36 months of experience. Python SQL machine learning",
            "strong",
            83,
            None,
            id="block-months",
        ),
        pytest.param("AI Engineer", "3-4 YOE. Python SQL", "good", 77, None, id="block-yoe"),
        pytest.param("AI/ML Intern - 2026 batch only", None, "strong", 87, None, id="block-batch"),
        pytest.param(
            "AI Engineer",
            "Immediate joiners only. Python SQL machine learning",
            "strong",
            83,
            None,
            id="block-immediate",
        ),
        pytest.param(
            "AI Engineer Intern",
            "Must start October 2026. Python SQL",
            "strong",
            88,
            None,
            id="block-intern-start",
        ),
        pytest.param(
            "AI Engineer",
            "Prior internship experience mandatory. Python SQL",
            "strong",
            88,
            None,
            id="check-intern-history",
        ),
        pytest.param(
            "AI Engineer",
            "Complementary health screening for 35 yrs. and above",
            "below",
            56,
            35,
            id="ignore-benefit",
        ),
        pytest.param(
            "AI Engineer",
            "Apply by 1 September 2026. Python SQL machine learning",
            "strong",
            83,
            None,
            id="exclude-expired",
        ),
        pytest.param(
            "AI Engineer",
            "Our company uses Python SQL machine learning. Java mandatory.",
            "strong",
            83,
            None,
            id="ignore-boilerplate",
        ),
        pytest.param(
            "AI Engineer",
            "Master's degree or MBA required. Python SQL machine learning",
            "strong",
            83,
            None,
            id="check-degree",
        ),
        pytest.param("AI Video Creator Intern", None, "strong", 87, None, id="exclude-creative"),
    ],
)
def test_v1_before_shadow(cfg, title, description, band, fit, minimum):
    b = process(raw(title, description), cfg, now=FIXTURE_NOW)
    assert (b.evaluation.band.value, b.fit.total, b.job.experience.min_years) == (band, fit, minimum)


def test_v1_partial_can_replace_full_and_reopen_rejected(cfg):
    store = JobStore()
    full = replace(
        raw("AI Engineer", "4 years of professional experience required."), source="greenhouse:example"
    )
    first = ingest(store, full, cfg, now=FIXTURE_NOW)
    assert first.record.last_eval["decision"] == "reject"
    assert first.jd_text is None
    partial = replace(full, source="adzuna", description_text="Build models", description_is_partial=True)
    second = ingest(store, partial, cfg, now=FIXTURE_NOW)
    assert second.record is first.record
    assert second.record.last_eval["decision"] == "accept"
    assert select_new(store).shown == [first.record]


def test_v1_extra_strong_and_duplicate_marked_without_message(cfg):
    store = JobStore()
    report = RunReport(FIXTURE_NOW, False)
    for i in range(10):
        posting = replace(
            raw(f"AI Engineer Intern role{i}", "Python SQL"),
            url=f"https://example.org/jobs/{i}",
            source_job_id=str(i),
        )
        report.ingested.append(ingest(store, posting, cfg, now=FIXTURE_NOW))
    records = [item.record for item in report.ingested]
    records[-1].probable_duplicate_of = records[0].veyra_id
    out = compose(report, store, cfg, now=FIXTURE_NOW)
    message = " ".join(out.messages)
    assert sum(r.title in message for r in records) == 8
    assert out.csv_rows == len(out.to_mark) == 10
    assert deliver(out.to_mark, lambda: None, now=FIXTURE_NOW)
    assert all(r.notified_at for r in records)


def test_partial_labels_never_count_as_skips():
    jobs = list("abcdef")
    assert metrics(jobs, {}) == {}
    assert metrics(jobs, dict.fromkeys(jobs[:5], 2)) == {"precision@5": 1}
    assert metrics(["a"], {"a": 0}) == {"precision@5": 0, "precision@10": 0}
    with pytest.raises(ValueError):
        metrics(["a", "a"], {})


def test_health_aggregation_counts_partial_runs_and_repeated_retrievals():
    sources = {
        "workday:one": {"status": "partial", "retrieved": 0, "new": 0},
        "workday:two": {"status": "ok", "retrieved": 10, "new": 1},
    }
    summary = source_summary([("a", {"sources": sources}), ("b", {"sources": sources})])
    assert summary["workday"] == {"ok": 2, "partial": 2, "retrieved": 20, "new_non_reject": 2}


def test_graded_metrics_and_recall_use_whole_pool():
    jobs = list("abcdefghijk")
    grades = dict.fromkeys(jobs, 0) | {"a": 1, "b": 2, "k": 2}
    result = metrics(jobs, grades)
    assert result["precision@5"] == 0.2
    assert result["precision@10"] == 0.1
    assert result["recall@10"] == 0.5
    assert 0 < result["ndcg@10"] < 1
    assert metrics(sorted(jobs, key=grades.get, reverse=True), grades)["ndcg@10"] == 1


def test_private_labels_are_run_specific_and_errors_redacted(tmp_path):
    path = tmp_path / "input.jsonl"
    line = json.dumps({"job": "x", "run_at": "t", "intent": "maybe", "note": "private"})
    path.write_text(line)
    assert load_labels(path) == {("t", "x"): 1}
    for invalid in (line, "private", line.replace("maybe", "applied")):
        path.write_text(line + "\n" + invalid)
        with pytest.raises(ValueError, match="line 2") as error:
            load_labels(path)
        assert "private" not in str(error.value)
