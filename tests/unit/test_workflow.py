"""The scheduled workflow (HANDOFF §14 M7) keeps the properties the spec requires."""

from __future__ import annotations

from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "veyra.yml"


def load() -> dict:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    data["on"] = data.pop(True, data.get("on"))  # YAML 1.1 reads the key `on` as True
    return data


def test_schedule_inputs_concurrency_timeout() -> None:
    wf = load()
    assert wf["on"]["schedule"] == [{"cron": "47 1 * * *"}]  # 07:17 IST
    inputs = wf["on"]["workflow_dispatch"]["inputs"]
    assert {k: v["type"] for k, v in inputs.items()} == {
        "dry_run": "boolean",
        "baseline": "boolean",
        "force": "boolean",
    }
    assert all(v["default"] is False for v in inputs.values())
    assert wf["concurrency"] == {"group": "veyra-state", "cancel-in-progress": False}
    job = wf["jobs"]["run"]
    assert job["timeout-minutes"] == 20
    assert wf["permissions"] == {"contents": "write"}


def test_steps_state_run_save_alert() -> None:
    steps = {s.get("name", s.get("uses")): s for s in load()["jobs"]["run"]["steps"]}
    checkout = steps["Check out state (branch veyra-state → .state/)"]["run"]
    assert "git fetch --depth=1 origin veyra-state" in checkout and "--orphan veyra-state" in checkout

    run = steps["Run Veyra"]
    assert "veyra run $args" in run["run"] and "--state-dir .state/state" in run["run"]
    # both triggers (external on-time dispatch, late GitHub cron) → one digest a day unless forced
    assert 'if [ "${{ inputs.force }}" != "true" ]; then args="$args --once-per-day"; fi' in run["run"]
    assert run["env"]["TELEGRAM_BOT_TOKEN"] == "${{ secrets.TELEGRAM_BOT_TOKEN }}"

    save = steps["Save state to veyra-state"]
    # saved even when the send failed, never on a dry run
    assert "always()" in save["if"] and "inputs.dry_run != true" in save["if"]
    assert "git push -q origin HEAD:refs/heads/veyra-state" in save["run"]

    alert = steps["Alert on failure"]
    assert alert["if"] == "failure()" and "Veyra run failed" in alert["run"]
    assert "${TELEGRAM_BOT_TOKEN}" in alert["run"] and "echo" not in alert["run"]  # token never echoed
