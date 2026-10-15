"""HANDOFF §14 M10: the Sunday report renders from fixture state (snapshot); missed.yaml recall is reported
with rejection reasons; the applications funnel; `veyra check-missed` and `veyra report weekly`."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from tests.unit.config.conftest import CONFIG_DIR
from tests.unit.digest.conftest import assert_snapshot
from veyra.cli import main
from veyra.config import VeyraConfig, load_config
from veyra.dedupe import ingest, select_new
from veyra.evaluate.explain import evaluation_fixtures, load_fixture, posting_from_dict
from veyra.reports.applications import Application, ApplicationsError, funnel, funnel_lines, load_applications
from veyra.reports.missed import MissedEntry, check_missed, load_missed, recall_line
from veyra.reports.weekly import render_weekly
from veyra.store.jsonl_store import JobStore, append_run, deliver

SUNDAY = datetime(2026, 9, 27, 1, 47, tzinfo=UTC)  # Sun 27 Sep, 07:17 IST
GOLDEN = Path(__file__).resolve().parents[2] / "fixtures" / "jobs"


@pytest.fixture(scope="module")
def cfg() -> VeyraConfig:
    return load_config(CONFIG_DIR)


@pytest.fixture
def store(cfg: VeyraConfig) -> JobStore:
    """A week of runs: golden jobs arrive on different days, the case-9 pair is linked, digests were sent."""
    s = JobStore()
    for n, path in enumerate(evaluation_fixtures(GOLDEN)):
        fx = load_fixture(path)
        day = SUNDAY - timedelta(days=n % 6 + 1)
        ingest(s, fx.raw, cfg, now=day)
    data = yaml.safe_load((GOLDEN / "09_workday_plus_linkedin_email.yaml").read_text(encoding="utf-8"))
    for i, run in enumerate(data["runs"]):
        for p in run["postings"]:
            ingest(
                s,
                posting_from_dict(p, stem="09", now=SUNDAY - timedelta(days=2 - i)),
                cfg,
                now=SUNDAY - timedelta(days=2 - i),
            )
    deliver(select_new(s).to_mark, lambda: None, now=SUNDAY - timedelta(days=1))
    return s


def runs() -> list[dict]:
    out = []
    for d in range(6, 0, -1):
        at = SUNDAY - timedelta(days=d)
        citi = {"status": "failed" if d in (2, 3) else "ok", "retrieved": 0 if d in (2, 3) else 220}
        out.append({"run_at": at.isoformat(), "sent": d != 4, "sources": {
            "workday:citi": citi, "greenhouse:pubmatic": {"status": "ok", "retrieved": 80},
            "fixture": {"status": "ok", "retrieved": 5}}})  # fmt: skip
    out.append({"run_at": (SUNDAY - timedelta(days=9)).isoformat(), "sent": True, "sources": {}})  # too old
    return out


def by_title(store: JobStore, title: str):
    return next(r for r in store if r.title == title)


def missed_entries(store: JobStore) -> list[MissedEntry]:
    shown = next(r for r in store if r.notified_at and not r.baseline and r.last_eval["band"] == "strong")
    return [
        MissedEntry(url=shown.sources[0].url + "?utm_source=x", found_on="LinkedIn"),  # by URL
        MissedEntry(url="https://elsewhere.example/1", company="Acme Analytics", title="Senior Data Scientist",
                    found_on="Naukri"),  # by company + title → rejected: SENIORITY
        MissedEntry(url="https://elsewhere.example/2", company="Acme Retail", title="Data Analyst", found_on="friend"),
        MissedEntry(url="https://elsewhere.example/3", company="Nowhere Ltd", title="ML Engineer",
                    found_on="Instahyre"),
    ]  # fmt: skip


# ── missed.yaml recall (acceptance) ───────────────────────────────────────────


def test_missed_recall_reports_rejection_reasons(store: JobStore, cfg: VeyraConfig) -> None:
    senior = by_title(store, "Senior Data Scientist")
    analyst = by_title(store, "Data Analyst")
    results = check_missed(missed_entries(store), list(store), cfg)
    outcomes = [(r.outcome, r.record.veyra_id if r.record else None) for r in results]
    assert outcomes[0][0] == "shown"
    assert outcomes[1] == ("rejected", senior.veyra_id) and "SENIORITY" in results[1].detail
    assert outcomes[2] == ("not shown", analyst.veyra_id) and "band below" in results[2].detail
    assert outcomes[3] == ("not seen", None) and "Instahyre" in results[3].detail
    assert recall_line(results) == "Missed jobs: 4 logged · Veyra saw 3 (75% recall) · 1 were in a digest"


def test_missed_yaml_loading(tmp_path: Path) -> None:
    path = tmp_path / "missed.yaml"
    path.write_text("- {url: 'https://x.example/1', company: Acme, title: ML Engineer, found_on: LinkedIn, "
                    "date: 2026-09-20}\n", encoding="utf-8")  # fmt: skip
    (e,) = load_missed(path)
    assert (e.company, e.date) == ("Acme", date(2026, 9, 20))
    assert load_missed(tmp_path / "absent.yaml") == []
    path.write_text("- {company: Acme}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="needs a url"):
        load_missed(path)


# ── applications funnel ───────────────────────────────────────────────────────


def test_funnel_uses_each_jobs_latest_status() -> None:
    d = date(2026, 9, 20)
    apps = [
        Application("vy_a", "saved", d), Application("vy_a", "applied", d + timedelta(1)),
        Application("vy_a", "interview", d + timedelta(5)),
        Application("vy_b", "applied", d), Application("vy_b", "rejected", d + timedelta(3)),
        Application("vy_c", "skipped", d, "location"), Application("vy_d", "skipped", d, "location"),
        Application("vy_e", "saved", d), Application("vy_zz", "applied", d),
    ]  # fmt: skip
    f = funnel(apps, known=lambda job: job != "vy_zz")
    assert f.jobs == 6
    assert f.reached == {"applied": 3, "oa": 1, "interview": 1, "offer": 0}
    assert f.current == {"interview": 1, "rejected": 1, "skipped": 2, "saved": 1, "applied": 1}
    assert f.skip_reasons == {"location": 2} and f.applied_from_veyra == 2 and f.unknown_ids == ["vy_zz"]
    lines = funnel_lines(f)
    assert lines[0] == "Applications: 6 jobs logged · applied 3 → oa 1 → interview 1 → offer 0 · rejected 1"
    assert "V1 goal: 2/10 applications to Veyra jobs" in "\n".join(lines)


def test_applications_yaml_validation(tmp_path: Path) -> None:
    path = tmp_path / "applications.yaml"
    path.write_text("- {job: vy_a, status: applied, date: 2026-09-20}\n"
                    "- {job: vy_b, status: ignored, date: 2026-09-21, ignored_reason: location}\n"
                    "- {job: vy_c, status: skipped, date: 2026-09-22, reason: company}\n", encoding="utf-8")  # fmt: skip
    # pre-M11 entries still load: `ignored` is now `skipped`, `ignored_reason` is now `reason`
    assert [(a.status, a.reason) for a in load_applications(path)] == [
        ("applied", None), ("skipped", "location"), ("skipped", "company"),
    ]  # fmt: skip
    path.write_text("- {job: vy_a, status: hired, date: 2026-09-20}\n", encoding="utf-8")
    with pytest.raises(ApplicationsError, match="status must be one of"):
        load_applications(path)
    path.write_text(
        "- {job: vy_a, status: ignored, date: 2026-09-20, ignored_reason: bored}\n", encoding="utf-8"
    )
    with pytest.raises(ApplicationsError, match="ignored_reason"):
        load_applications(path)
    assert load_applications(tmp_path / "none.yaml") == []
    assert funnel_lines(funnel([])) == [
        "Applications: none logged yet (/applied in Telegram, or data/applications.yaml)."
    ]


# ── the Sunday report (acceptance: renders from fixture state) ────────────────


def test_weekly_snapshot(store: JobStore, cfg: VeyraConfig) -> None:
    apps = [Application(r.veyra_id, "applied", date(2026, 9, 25)) for r in list(store)[:2]]
    messages = render_weekly(
        list(store), runs(), cfg, now=SUNDAY,
        missed=check_missed(missed_entries(store), list(store), cfg), funnel=funnel(apps),
    )  # fmt: skip
    assert len(messages) == 1
    text = messages[0]
    assert text.startswith("<b>Veyra · Weekly</b> — 7 days to 27 Sep")
    assert "6 runs · 5 digests sent" in text  # the 9-day-old run is outside the window
    assert "<pre>" in text and "workday:citi" in text
    assert "Overlap: email+workday 1" in text
    assert "rejected: Senior Data Scientist — Acme Analytics: SENIORITY" in text
    assert "V1 goal: 2/10" in text
    assert_snapshot("weekly", text)


def test_weekly_counts(store: JobStore, cfg: VeyraConfig) -> None:
    (text,) = render_weekly(list(store), runs(), cfg, now=SUNDAY)
    citi_row = next(line for line in text.split("\n") if line.startswith("workday:citi")).removesuffix(
        "</pre>"
    )
    assert citi_row.split()[1:] == ["880", "0", "0", "2"]  # 4 ok runs × 220, no stored jobs, 2 failed runs
    assert "Missed jobs: none logged" in text


def test_weekly_with_no_runs(cfg: VeyraConfig) -> None:
    (text,) = render_weekly([], [], cfg, now=SUNDAY)
    assert "0 runs · 0 digests sent · 0 new jobs" in text and "(no runs in the last 7 days)" in text


# ── CLI ───────────────────────────────────────────────────────────────────────


def test_cli_check_missed_and_report_weekly(store: JobStore, tmp_path: Path, capsys) -> None:
    state, data = tmp_path / "state", tmp_path / "data"
    store.save(state)
    for run in runs():
        append_run(state, run)
    data.mkdir()
    entries = [{"url": e.url, "company": e.company, "title": e.title, "found_on": e.found_on}
               for e in missed_entries(store)]  # fmt: skip
    (data / "missed.yaml").write_text(yaml.safe_dump(entries), encoding="utf-8")
    (data / "applications.yaml").write_text("[]\n", encoding="utf-8")

    assert (
        main(
            [
                "--config-dir",
                str(CONFIG_DIR),
                "check-missed",
                "--state-dir",
                str(state),
                "--data-dir",
                str(data),
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert (
        "75% recall" in out
        and "rejected   Senior Data Scientist — Acme Analytics" in out
        and "SENIORITY" in out
    )

    assert (
        main(
            [
                "--config-dir",
                str(CONFIG_DIR),
                "report",
                "weekly",
                "--state-dir",
                str(state),
                "--data-dir",
                str(data),
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert out.startswith("<b>Veyra · Weekly</b>") and "Applications: none logged yet" in out


def test_cli_reports_bad_yaml(tmp_path: Path, capsys) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "applications.yaml").write_text(
        "- {job: vy_a, status: hired, date: 2026-09-20}\n", encoding="utf-8"
    )
    code = main(["--config-dir", str(CONFIG_DIR), "report", "weekly", "--state-dir", str(tmp_path / "s"),
                 "--data-dir", str(data)])  # fmt: skip
    assert code == 1 and "status must be one of" in capsys.readouterr().err


def test_bad_data_file_never_breaks_the_sunday_run(store: JobStore, cfg: VeyraConfig, tmp_path: Path) -> None:
    """A hand-edit mistake drops that section with a warning; the digest and the rest of the report go out."""
    from veyra.runner import RunReport, compose

    (tmp_path / "applications.yaml").write_text("[]\n\n- {job: vy_x, status: applied, date: 2026-09-26}\n",
                                                encoding="utf-8")  # fmt: skip
    (tmp_path / "missed.yaml").write_text("- {title: no url}\n", encoding="utf-8")
    out = compose(RunReport(started_at=SUNDAY, baseline=False), store, cfg, now=SUNDAY, data_dir=tmp_path)
    assert out.messages and out.weekly
    assert out.weekly[0].startswith("<b>Veyra · Weekly</b>")
    warning = out.weekly[-1]
    assert warning.startswith("⚠️ <b>Weekly report: fix these files</b>")
    assert "data/missed.yaml entry 1: needs a url" in warning
    assert "data/applications.yaml line 3: not valid YAML" in warning
