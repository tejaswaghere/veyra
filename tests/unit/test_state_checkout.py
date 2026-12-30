"""Exercise the actual checkout shell logic with stubbed Git in an empty test directory."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from tests.unit.test_workflow import WORKFLOW, load

STUBS = """
git() {
  case "$1" in
    fetch) return "$FETCH" ;;
    ls-remote) return "$LOOKUP" ;;
    worktree) echo checkout ;;
    -C) echo bootstrap ;;
    cat-file) return 0 ;;
    *) exit 99 ;;
  esac
}
find() { return 0; }
"""


@pytest.mark.parametrize(
    ("baseline", "fetch", "lookup", "files", "expected"),
    [
        ("false", 0, 0, True, "existing"),
        ("false", 0, 0, False, "blocked"),
        ("false", 1, 2, False, "blocked"),
        ("true", 1, 0, False, "blocked"),
        ("true", 1, 128, False, "blocked"),
        ("true", 1, 2, False, "bootstrap"),
    ],
)
def test_daily_state_guard(tmp_path, baseline, fetch, lookup, files, expected):
    bash = shutil.which("bash")
    if os.name == "nt" and (git := shutil.which("git")):
        bundled = Path(git).parents[1] / "bin" / "bash.exe"
        bash = str(bundled) if bundled.exists() else None
    if not bash:
        pytest.skip("Bash unavailable")
    step = next(s for s in load()["jobs"]["run"]["steps"] if s.get("id") == "state")
    assert step["env"]["BASELINE"] == "${{ inputs.baseline }}"
    if files:
        state = tmp_path / ".state" / "state"
        state.mkdir(parents=True)
        for name in ("runs.jsonl", "jobs.jsonl"):
            (state / name).write_text("{}\n")
    result = subprocess.run(
        [bash, "--noprofile", "--norc", "-c", STUBS + step["run"]],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={**os.environ, "BASELINE": baseline, "FETCH": str(fetch), "LOOKUP": str(lookup)},
    )
    assert result.returncode == (1 if expected == "blocked" else 0), result.stderr
    assert ("bootstrap" in result.stdout) == (expected == "bootstrap")
    if fetch and expected == "blocked":
        assert "checkout" not in result.stdout


def test_sync_rejects_empty_state():
    data = yaml.safe_load((WORKFLOW.parent / "veyra-sync.yml").read_text(encoding="utf-8"))
    steps = data["jobs"]["sync"]["steps"]
    checkout = next(step["run"] for step in steps if step.get("name", "").startswith("Check out state"))
    assert "test -s .state/state/jobs.jsonl" in checkout and "test -s .state/state/runs.jsonl" in checkout
