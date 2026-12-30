from datetime import UTC, datetime, timedelta

import pytest

from trial import freeze, history, previous, report
from veyra.store.outcomes import Outcome

T = datetime(2026, 9, 10, 22, tzinfo=UTC)
POOL = {"vy_a": {"group": "vy_a", "lane": "check", "source": "board"}}


def test_freeze_once_and_exclude_calibration(tmp_path):
    for _ in range(2):
        freeze(tmp_path, T, POOL, ["vy_a"], ["vy_a"], calibration=True)
    assert (tmp_path / "2026-09-11.json").is_file()
    assert report(history(tmp_path), [])["paired_days"] == 0
    assert previous(history(tmp_path)) == ({"vy_a"}, {"vy_a": "check"})
    assert not history(tmp_path, T.date())
    with pytest.raises(ValueError, match="already frozen"):
        freeze(tmp_path, T, POOL, [], [])
    with pytest.raises(ValueError, match="backfill"):
        freeze(tmp_path, T - timedelta(days=1), POOL, [], [])


def test_partial_coverage_and_time(tmp_path):
    freeze(tmp_path, T, POOL, ["vy_a"], ["vy_a"])
    freeze(tmp_path, T + timedelta(days=1), POOL, [], [])
    event = Outcome(id="example123", job="vy_a", at=T + timedelta(hours=1), kind="applied", resume="v3")
    s = report(history(tmp_path), [event], {(T.isoformat(), "vy_a"): 2})
    assert s["paired_days"] == 2 and s["new_this_week"] == 1
    assert s["brief"]["would_apply"] == s["baseline"]["rated"] == 1
    assert s["cohort_by_source"]["board"]["applied"] == 1
    assert s["median_hours_to_application"] == 1 and s["resume_versions"] == {"v3": 1}
    assert report(history(tmp_path), [])["brief"]["skip"] == 0


def test_partial_day_cannot_enter_comparison(tmp_path):
    import json

    from trial import ensure_complete

    f = tmp_path / "run.health.json"
    expected = {"greenhouse:x", "lever:y"}
    data = dict(
        start=T.isoformat(),
        end=T.isoformat(),
        boards={"greenhouse:x": {"listed": 1}, "lever:y": {"listed": 0}},
        complete=False,
    )
    f.write_text(json.dumps(data))
    (tmp_path / "run.jsonl").write_text(json.dumps({"source": "greenhouse:x", "retrieved_at": T.isoformat()}))
    with pytest.raises(ValueError, match="coverage"):
        ensure_complete(tmp_path, T, expected)
    data["complete"] = True
    f.write_text(json.dumps(data))
    ensure_complete(tmp_path, T, expected)
    with pytest.raises(ValueError, match="coverage"):
        ensure_complete(tmp_path, T, expected | {"ashby:z"})
    (tmp_path / "run.jsonl").write_text("")
    with pytest.raises(ValueError, match="counts"):
        ensure_complete(tmp_path, T, expected)
