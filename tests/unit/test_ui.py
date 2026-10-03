"""`veyra ui` (M13): the applications tracker, "check status" links, the page payload and the CLI."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from tests.unit.config.conftest import CONFIG_DIR
from tests.unit.reports.test_reports import SUNDAY, store  # noqa: F401 (pytest fixture)
from veyra.cli import main
from veyra.config import VeyraConfig, load_config
from veyra.models import JobRecord, SourceRef
from veyra.reports.applications import Application
from veyra.store.jsonl_store import JobStore
from veyra.ui import (
    LINKEDIN_APPLIED,
    page_data,
    posting_url,
    progress_url,
    render_page,
    tracker_csv,
    tracker_rows,
    workday_home,
)

T = datetime(2026, 10, 1, tzinfo=UTC)


@pytest.fixture(scope="module")
def cfg() -> VeyraConfig:
    return load_config(CONFIG_DIR)


def src(source: str, url: str) -> SourceRef:
    return SourceRef(source, url.rsplit("/", 1)[-1], url, T, T)


def with_sources(
    rec: JobRecord, *sources: SourceRef, vid: str | None = None, dup: str | None = None
) -> JobRecord:
    return replace(rec, sources=list(sources), veyra_id=vid or rec.veyra_id, probable_duplicate_of=dup)


@pytest.mark.parametrize(
    ("url", "home"),
    [
        ("https://citi.wd5.myworkdayjobs.com/2/job/Pune/ML-Engineer_123", "https://citi.wd5.myworkdayjobs.com/2/userHome"),
        ("https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/India/X_JR1",
         "https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/userHome"),
        ("https://boards.greenhouse.io/pubmatic/jobs/1", None),
        ("https://citi.wd5.myworkdayjobs.com/job/x", None),  # no site segment
    ],
)  # fmt: skip
def test_workday_home(url: str, home: str | None) -> None:
    assert workday_home(url) == home


def test_links_follow_the_duplicate_to_the_employer(store: JobStore) -> None:  # noqa: F811
    base = next(iter(store))
    workday = with_sources(
        base, src("workday:citi", "https://citi.wd5.myworkdayjobs.com/2/job/Pune/ML_1"), vid="vy_wd"
    )
    adzuna = with_sources(base, src("adzuna", "https://www.adzuna.in/details/1"), vid="vy_az", dup="vy_wd")
    linkedin = with_sources(base, src("email:linkedin", "https://www.linkedin.com/jobs/view/9/"), vid="vy_li")
    lever = with_sources(base, src("lever:mindtickle", "https://jobs.lever.co/mindtickle/1"), vid="vy_lv")
    records = {r.veyra_id: r for r in (workday, adzuna, linkedin, lever)}

    # the Adzuna copy of a Workday job: the employer's posting and its candidate home
    assert posting_url(adzuna, records) == "https://citi.wd5.myworkdayjobs.com/2/job/Pune/ML_1"
    assert progress_url(adzuna, records) == "https://citi.wd5.myworkdayjobs.com/2/userHome"
    assert progress_url(workday, records) == "https://citi.wd5.myworkdayjobs.com/2/userHome"
    assert progress_url(linkedin, records) == LINKEDIN_APPLIED
    assert progress_url(lever, records) is None  # no candidate portal: updates come by email
    assert posting_url(lever, records) == "https://jobs.lever.co/mindtickle/1"


def test_tracker_rows_latest_status_first_applied_date(store: JobStore) -> None:  # noqa: F811
    a, b = list(store)[:2]
    records = {a.veyra_id: a, b.veyra_id: b}
    apps = [
        Application(a.veyra_id, "saved", date(2026, 9, 20)),
        Application(a.veyra_id, "applied", date(2026, 9, 22)),
        Application(a.veyra_id, "interview", date(2026, 9, 30), note="round 1"),
        Application(b.veyra_id, "applied", date(2026, 9, 25)),
        Application("vy_typo000000", "applied", date(2026, 9, 26)),
    ]
    rows = tracker_rows(apps, records)
    assert [r.veyra_id for r in rows] == ["vy_typo000000", b.veyra_id, a.veyra_id]  # newest application first
    ra = rows[-1]
    assert (ra.status, ra.applied_on, ra.updated_on, ra.note) == (
        "interview",
        date(2026, 9, 22),
        date(2026, 9, 30),
        "round 1",
    )
    assert ra.days_since(date(2026, 10, 4)) == 12 and ra.title == a.title and ra.known
    assert not rows[0].known and rows[0].title == "(not in Veyra's state)"

    text = tracker_csv(rows, today=date(2026, 10, 4)).decode("utf-8")
    assert text.startswith("﻿applied_on,days_since,status,updated_on,company,title")
    assert f"2026-09-22,12,interview,2026-09-30,{a.company_display}," in text


def test_ignored_only_has_no_applied_date(store: JobStore) -> None:  # noqa: F811
    a = next(iter(store))
    [row] = tracker_rows([Application(a.veyra_id, "ignored", date(2026, 9, 20), "location")], {a.veyra_id: a})
    assert row.applied_on is None and row.days_since(date(2026, 10, 4)) is None


def test_page_embeds_data_safely(store: JobStore, cfg: VeyraConfig) -> None:  # noqa: F811
    first = next(iter(store))
    records = {r.veyra_id: r for r in store}
    records[first.veyra_id] = replace(
        first, title="</script><b>x</b>"
    )  # must not break out of the JSON block
    apps = [Application(first.veyra_id, "applied", date(2026, 9, 26))]
    data = page_data(records, apps, cfg, now=SUNDAY, last_run=None)
    assert len(data["jobs"]) == len(records) and data["tracker"][0]["status"] == "applied"
    assert {j["app"] for j in data["jobs"] if j["id"] == first.veyra_id} == {"applied"}
    assert data["tiers"]["1"] == "Pune"

    page = render_page(data)
    assert page.count("</script>") == 2  # the data block's and the code's; the title's is escaped
    payload = re.search(r'<script id="data" type="application/json">(.*?)</script>', page, re.S).group(1)
    assert json.loads(payload)["jobs"][0]["t"] or True
    assert any(j["t"] == "</script><b>x</b>" for j in json.loads(payload)["jobs"])


def test_cli_ui_builds_page_and_tracker(store: JobStore, tmp_path: Path, capsys) -> None:  # noqa: F811
    state, data, out = tmp_path / "state", tmp_path / "data", tmp_path / "site"
    state.mkdir()
    data.mkdir()
    store.save(state)
    job = next(iter(store)).veyra_id
    (data / "applications.yaml").write_text(
        f"- {{job: {job}, status: applied, date: 2026-09-26}}\n", encoding="utf-8"
    )
    args = ["--config-dir", str(CONFIG_DIR), "ui", "--state-dir", str(state), "--data-dir", str(data),
            "--out", str(out), "--no-pull", "--no-open"]  # fmt: skip
    assert main(args) == 0
    assert f"{len(store)} jobs, 1 tracked applications" in capsys.readouterr().out
    assert (out / "index.html").read_text(encoding="utf-8").startswith("<!doctype html>")
    assert job in (out / "tracker.csv").read_text(encoding="utf-8-sig")


def test_cli_ui_without_state(tmp_path: Path, capsys) -> None:
    args = [
        "--config-dir",
        str(CONFIG_DIR),
        "ui",
        "--state-dir",
        str(tmp_path / "none"),
        "--no-pull",
        "--no-open",
    ]
    assert main(args) == 2
    assert "no jobs.jsonl" in capsys.readouterr().err
