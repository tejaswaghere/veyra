import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from morning import render, write_preview
from shadow_review import ordered
from tests.unit.test_candidate import profile as profile_fixture
from tests.unit.test_candidate import save
from veyra.candidate import load_candidate
from veyra.config import load_config
from veyra.evaluate.explain import FIXTURE_NOW as NOW
from veyra.evaluate.explain import posting_from_dict
from veyra.evaluate.proof import examples
from veyra.evaluate.shadow import assess
from veyra.normalize.posting import normalize_posting
from veyra.store.outcomes import Outcome, handled, import_file, ledger, totals

profile = profile_fixture


def event(kind="saved", id="example001", **kw):
    return Outcome(id=id, job="vy_01", at=datetime.now(UTC), kind=kind, **kw)


def test_import_roundtrip_and_rollback(tmp_path):
    sub = tmp_path / "shadow" / "stamp"
    sub.mkdir(parents=True)
    (sub / "review.json").write_text('{"audit":[{"job":"vy_01"}]}')
    download = tmp_path / "activity.jsonl"
    applied = event("applied", "example002", resume="version.pdf")
    download.write_text(event().model_dump_json() + "\n" + applied.model_dump_json() + "\n")
    first = import_file(tmp_path, download)
    assert totals(first) == {"saved": 1, "applied": 1}
    assert import_file(tmp_path, download) == first
    assert handled(first) == {"vy_01"}
    bad = event("undo", "example004", undoes="missing")
    download.write_text(event("offer", "example003").model_dump_json() + "\n" + bad.model_dump_json())
    with pytest.raises(ValueError):
        import_file(tmp_path, download)
    assert ledger(tmp_path / "outcomes.sqlite3") == first
    download.write_text(event("undo", "example005", undoes=applied.id).model_dump_json())
    assert not handled(import_file(tmp_path, download))
    download.write_text(applied.model_copy(update={"note": "SENSITIVE"}).model_dump_json())
    with pytest.raises(ValueError, match="Conflicting"):
        import_file(tmp_path, download)


def test_unknown_job_is_never_logged(tmp_path):
    p = tmp_path / "download"
    p.write_text(event(note="SENSITIVE").model_dump_json())
    with pytest.raises(ValueError, match="Invalid private event") as e:
        import_file(tmp_path, p)
    assert "SENSITIVE" not in str(e.value)


def test_html_safety():
    body = render({"input": "</script><script>bad()</script>"})
    assert body.count("</script>") == 1 and "innerHTML" not in body


def test_review_examples_exclude_plans(profile, tmp_path):
    p = load_candidate(save(tmp_path, profile))
    found = examples(p, "Evaluate the machine learning model.")
    assert len(found) == 1 and found[0].ref == "projects.one.a"
    profile["projects"]["one"]["status"] = "planned"
    assert not examples(load_candidate(save(tmp_path, profile)), "Run tests")


def test_morning_end_to_end(profile, tmp_path):
    profile["availability"]["internship_months"] = 6
    p = load_candidate(save(tmp_path, profile))
    cfg = load_config("config")
    text = "A 6-month full-time internship onsite, with a competitive stipend. Build AI applications."
    raw = posting_from_dict(
        dict(title="Software Engineer Intern", description=text, locations=["Pune"]), stem="job", now=NOW
    )
    job = normalize_posting(raw, cfg)
    a = assess(job, p, cfg, now=NOW)
    rec = SimpleNamespace(
        veyra_id="vy_01", last_eval={}, probable_duplicate_of=None, status="open", notified_at=None
    )
    rows = ordered(
        [
            dict(
                normalized=job,
                job="vy_01",
                record=rec,
                assessment=a,
                url="https://jobs.lever.co/a",
                description=text,
                checks=a.checks,
            )
        ],
        p,
        NOW,
    )
    assert write_preview(tmp_path, rows, p, [], NOW) == ["vy_01"]
    message = (tmp_path / "telegram-preview.txt").read_text(encoding="utf8")
    assert "Stipend mentioned" in message and "6 months" in message and "Onsite" in message
    assert write_preview(tmp_path, rows, p, [event("applied")], NOW) == []
    assert "No new" in (tmp_path / "telegram-preview.txt").read_text(encoding="utf8")
    payload = (
        (tmp_path / "morning.html").read_text(encoding="utf8").split("const data=")[1].split(";\nconst $")[0]
    )
    assert len(json.loads(payload)["history"]) == 1


def test_paired_command_across_days(profile, tmp_path, monkeypatch):
    import sys
    from dataclasses import replace
    from datetime import timedelta

    from pydantic import TypeAdapter

    import calibrate
    import shadow_review
    from tests.unit.test_pilot import posting
    from veyra.models import RawPosting
    from veyra.pilot import Pilot

    root = tmp_path / "private"
    snapshots = root / "pilot"
    snapshots.mkdir(parents=True)
    save(tmp_path, profile).rename(root / "candidate.yaml")
    monkeypatch.setattr(calibrate, "ROOT", root)
    monkeypatch.setattr(shadow_review, "ROOT", root)
    monkeypatch.setattr(shadow_review, "load_applications", lambda _: [])
    monkeypatch.setattr(sys, "argv", ["shadow_review", "--freeze"])
    cfg = Pilot.load().configure(load_config("config"), NOW.date())
    raw = posting(
        title="Machine Learning Intern",
        url="https://job-boards.greenhouse.io/enterpret/jobs/123",
        description_text="Develop Python models.",
    )
    boards = {
        f"{c.source.type}:{c.id}": {"listed": int(f"{c.source.type}:{c.id}" == raw.source)}
        for c in cfg.sources.companies
        if c.enabled and c.source.type in {"ashby", "greenhouse", "lever"}
    }
    for n in range(3):
        stamp = NOW + timedelta(days=n)
        r = replace(raw, retrieved_at=stamp, locations_raw=("London, UK",) if n == 2 else ("Pune, India",))
        (snapshots / f"{n}.jsonl").write_bytes(TypeAdapter(RawPosting).dump_json(r))
        (snapshots / f"{n}.health.json").write_text(
            json.dumps(dict(start=stamp.isoformat(), end=stamp.isoformat(), boards=boards, complete=True))
        )
        shadow_review.main()
        path = root / "shadow" / stamp.strftime("%Y%m%dT%H%M%SZ")
        result = json.loads((path / "review.json").read_text())
        assert len(result["brief_ids"]) == int(n == 0)
        if n == 0:
            page = (path / "paired-review.html").read_text(encoding="utf8")
            assert "SENSITIVE" not in page
        else:
            assert "No new" in (path / "telegram-preview.txt").read_text(encoding="utf8")
    assert json.loads((root / "trial" / "weekly.json").read_text())["paired_days"] == 3


def test_archive_is_activity_only(tmp_path):
    from morning import archive

    past = tmp_path / "20260302T000000Z"
    past.mkdir()
    earlier = {"job": "vy_01", "company": "Synthetic", "title": "Job", "url": "javascript:bad()"}
    (past / "review.json").write_text(json.dumps({"snapshot": "2026-03-02T00:00:00Z", "audit": [earlier]}))
    current = tmp_path / "20260303T000000Z"
    assert not archive(current, {"vy_01"}, [event()])
    archived = archive(current, set(), [event()])
    assert len(archived) == 1 and archived[0]["url"] == "" and archived[0]["lane"] == "archive"
    assert not archive(tmp_path / "20260301T000000Z", set(), [event()])


def test_evidence_diversity_and_status(profile, tmp_path):
    claims = profile["employment"]["a"]["claims"] = {}
    for i in range(3):
        claims[str(i)] = dict(
            source="interview", review="reported", text="Built Python pipelines with ML model testing."
        )
    profile["projects"]["one"]["contributions"]["a"]["text"] = "Compared accuracy on unseen speakers."
    p = load_candidate(save(tmp_path, profile))
    results = examples(p, "Build ML models and test Python applications using speech data.")
    assert not results[0].confirmed
    assert results[1].ref == "projects.one.a"
    assert set(results[1].topics) == {"validation", "speech"}
