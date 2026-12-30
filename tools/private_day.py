"""One local day. Offline by default. No Telegram, application, login or production writes."""

import argparse
import json
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from veyra.clock import SystemClock
from veyra.digest.preview import IST


def status(folder: Path, day: date):
    """Treat an interrupted attempt as partial, including an empty file without metadata."""
    seen = False
    for source in folder.glob("*.jsonl"):
        try:
            stamp = datetime.strptime(source.stem, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        except ValueError:
            continue
        if stamp.tzinfo is None or stamp.astimezone(IST).date() != day:
            continue
        seen = True
        health = source.with_suffix(".health.json")
        if not health.exists() or not json.loads(health.read_text(encoding="utf8")).get("complete"):
            return "partial"
    return "present" if seen else "absent"


def execute(*command):
    return subprocess.run(
        [sys.executable, str(Path(__file__).with_name(command[0])), *command[1:]], check=False
    ).returncode


def run(root, day, *, collect, execute_step=execute):
    args = ("--day", day.isoformat())
    frozen = (root / "trial" / f"{day.isoformat()}.json").exists()
    ok = True
    available = {}
    for folder, opt in (("pilot", "--all-boards"), ("discovery", "--discovery")):
        state = status(root / folder, day)
        if state == "absent" and collect and not (folder == "pilot" and frozen):
            code = execute_step("collect_pilot.py", opt, "--collect")
            state = status(root / folder, day)
            if code:
                ok = False
        print(folder, state, flush=True)
        available[folder] = state == "present"
        ok &= available[folder]
        if folder == "pilot" and available[folder] and not frozen:
            ok &= execute_step("shadow_review.py", *args, "--freeze") == 0
    if all(available.values()):
        ok &= execute_step("opportunities.py", *args) == 0
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--collect", action="store_true", help="read public feeds only for missing cohorts today"
    )
    args = parser.parse_args()
    root = Path(".private")
    today = SystemClock().now().astimezone(IST).date()
    if not (root / "candidate.yaml").is_file():
        parser.error("Run from the project root with a valid private candidate file.")
    if not run(root, today, collect=args.collect):
        raise SystemExit("Day incomplete. Existing data retained. Check collection health before retrying.")


if __name__ == "__main__":
    main()
