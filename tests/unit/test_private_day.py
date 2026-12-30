import json
from datetime import date

from private_day import run

DAY = date(2027, 1, 1)


def test_day_reuses_existing_cohorts_and_respects_ist(tmp_path):
    calls = []

    def fake(tool, *args):
        calls.append((tool, *args))
        if tool == "collect_pilot.py":
            folder = tmp_path / ("pilot" if args[0] == "--all-boards" else "discovery")
            folder.mkdir()
            p = folder / "20261231T230000Z.jsonl"
            p.touch()
            p.with_suffix(".health.json").write_text(json.dumps({"complete": True}))
        if tool == "shadow_review.py":
            (tmp_path / "trial").mkdir()
            (tmp_path / "trial" / "2027-01-01.json").touch()
        return 0

    assert not run(tmp_path, DAY, collect=False, execute_step=fake)
    assert not calls
    assert run(tmp_path, DAY, collect=True, execute_step=fake)
    assert [c[0] for c in calls] == [
        "collect_pilot.py",
        "shadow_review.py",
        "collect_pilot.py",
        "opportunities.py",
    ]
    calls.clear()
    assert run(tmp_path, DAY, collect=True, execute_step=fake)
    assert calls == [("opportunities.py", "--day", DAY.isoformat())]


def test_never_retries_interrupted_collection(tmp_path):
    for folder in ["pilot", "discovery"]:
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "20270101T000322Z.jsonl").touch()

    def fail(*args):
        raise AssertionError("unexpected side effect")

    assert not run(tmp_path, DAY, collect=True, execute_step=fail)
