"""Read saved source counters from a local Git ref or state directory. Never contacts an employer."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from veyra.config import load_config
from veyra.store.jsonl_store import read_runs

_ISSUE = re.compile(
    r"(listing|detail|ingest|verification) "
    r"(HTTP [45]\d\d|SourceError|KeyError|TypeError|ValueError|AttributeError|"
    r"TimeoutError|RuntimeError|error|partial)"
)


@dataclass(frozen=True)
class Summary:
    counts: Counter
    last_ok: datetime | None
    zero_partial_streak: int
    latest_issue: str | None
    measured: int
    attempts: int
    texts: int


def summarize(runs: list[dict], source: str, window: int) -> Summary:
    """Count windowed observations, but calculate streaks and last OK across all saved runs."""
    last_ok = issue = None
    counts = Counter()
    streak = measured = attempts = texts = 0
    for index, run in enumerate(runs):
        row = run["sources"].get(source)
        if not row:
            continue
        status = row["status"]
        if status == "ok":
            last_ok = datetime.fromisoformat(run["run_at"])
        if status != "skipped":
            streak = streak + 1 if status == "partial" and row["retrieved"] == 0 else 0
            code = row.get("issue", "")
            issue = code if isinstance(code, str) and _ISSUE.fullmatch(code) else None
        if index < len(runs) - window:
            continue
        counts[status] += 1
        if "detail_attempts" in row and status != "skipped":
            measured += 1
            attempts += int(row["detail_attempts"])
            texts += int(row["detail_texts"])
    return Summary(counts, last_ok, streak, issue, measured, attempts, texts)


def git_runs(ref: str) -> list[dict]:
    tip = (
        subprocess.check_output(
            ["git", "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"], stderr=subprocess.DEVNULL
        )
        .decode()
        .strip()
    )
    raw = subprocess.check_output(["git", "show", f"{tip}:state/runs.jsonl"], stderr=subprocess.DEVNULL)
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--ref", default="origin/veyra-state")
    target.add_argument("--state-dir", type=Path)
    parser.add_argument("--runs", type=int, default=14)
    parser.add_argument("--all", action="store_true", help="include sources with only clean runs")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    cfg = load_config("config")
    zone = ZoneInfo(cfg.rules.digest.timezone)
    names = {"adzuna", "email:linkedin"} | {
        f"{c.source.type}:{c.id}" for c in cfg.sources.companies if c.enabled and c.source.type != "none"
    }
    try:
        runs = read_runs(args.state_dir) if args.state_dir else git_runs(args.ref)
        if not runs:
            parser.error("No saved runs")
        end = datetime.fromisoformat(runs[-1]["run_at"]).astimezone(zone)
        print(f"Last {min(args.runs, len(runs))} runs through {end:%Y-%m-%d %H:%M} {zone}")
        print("Source                    OK Partial Fail Warn Skip ZeroPartial LastOK      Texts/Calls Issue")
        for name in sorted(names):
            s = summarize(runs, name, args.runs)
            c = s.counts
            if not args.all and c["ok"] == min(len(runs), args.runs):
                continue
            last = s.last_ok.astimezone(zone).date().isoformat() if s.last_ok else "-"
            details = f"{s.texts}/{s.attempts}" if s.measured else "-"
            print(
                f"{name:25} {c['ok']:2} {c['partial']:7} {c['failed']:4} {c['warn_zero']:4} "
                f"{c['skipped']:4} {s.zero_partial_streak:11} {last:10} {details:>12} {s.latest_issue or '-'}"
            )
    except (subprocess.CalledProcessError, OSError, KeyError, ValueError, TypeError, AttributeError):
        parser.error("Could not read saved diagnostics. Check the state location and run format.")


if __name__ == "__main__":
    main()
