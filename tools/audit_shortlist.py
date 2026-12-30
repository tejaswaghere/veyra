"""Replay morning rankings from local Git snapshots. No network, credentials or state writes.

From the repo root, run python tools/audit_shortlist.py [--ref origin/veyra-state] [--days 30].
Requires an editable Veyra install. Historical scores are kept. The current ordering and
early-career title rules are used. These are evidence counts, not verified eligibility labels.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections import Counter
from datetime import datetime

from veyra.config import VeyraConfig, load_config
from veyra.dedupe import digest_order, select_new
from veyra.models import Band, JobRecord
from veyra.normalize.titles import is_early_career_title
from veyra.store.jsonl_store import JobStore, record_from_dict


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def replay(rev: str, run: dict, cfg: VeyraConfig) -> list[JobRecord]:
    now = datetime.fromisoformat(run["run_at"])
    store = JobStore()
    for line in git("show", f"{rev}:state/jobs.jsonl").splitlines():
        rec = record_from_dict(json.loads(line))
        if rec.notified_at == now:
            rec.notified_at = None
        store.add(rec)
    selected = select_new(store)
    # Older logs count suppressed duplicates in "shown". Don't silently compare different selections.
    if run["shown"] != len(selected.to_mark):
        raise ValueError(f"{rev}: selection count differs from saved run, inspect state format")
    return [r for r in digest_order(selected.shown, cfg) if r.last_eval["band"] in (Band.STRONG, Band.GOOD)]


def coverage(r: JobRecord) -> str:
    flags = r.last_eval["flags"]
    return next((key for key in ("no_jd", "partial_jd") if key in flags), "full")


def signal(r: JobRecord, cfg: VeyraConfig) -> bool:
    return (
        r.last_eval["exp"]["min"] == 0
        or r.last_eval["is_internship"]
        or is_early_career_title(r.title, cfg.rules.gates)
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="origin/veyra-state")
    parser.add_argument("--days", type=int, default=30, help="maximum successful non-baseline runs")
    parser.add_argument("--show", action="store_true", help="show original ranks of early-career leads")
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days must be positive")
    cfg = load_config("config")
    tip = git("rev-parse", "--verify", "--end-of-options", args.ref + "^{commit}").decode().strip()
    history = git("rev-list", "--first-parent", tip, "--", "state/runs.jsonl").decode().splitlines()
    by_policy: dict[str, list[JobRecord]] = {}
    days = empty = 0
    seen = set()
    print("Run date    Pool  Top10 signals  Pool signals  Full in top10")
    for rev in history:
        lines = git("show", f"{rev}:state/runs.jsonl").splitlines()
        if not lines:
            continue
        run = json.loads(lines[-1])
        if not run["sent"] or run["baseline"] or run["run_at"] in seen:
            continue
        seen.add(run["run_at"])
        rows = replay(rev, run, cfg)
        leads = [r for r in rows if signal(r, cfg)]
        # Same candidate pool and slot budget. Preserve existing order within each group.
        trial = sorted(rows, key=lambda r: (not signal(r, cfg), coverage(r) != "full"))
        capped = [r for r in rows if "experience_unverified" not in r.last_eval["flags"]]
        for policy, items in (
            ("Strong + Good", rows),
            ("Original top 10", rows[:10]),
            ("Evidence first", trial[:10]),
            ("Signals only", leads[:10]),
            ("Hide flagged only", capped[:10]),
        ):
            by_policy.setdefault(policy, []).extend(items)
        first = rows[:10]
        print(
            f"{run['run_at'][:10]}  {len(rows):4}  {sum(signal(r, cfg) for r in first):13}"
            f"  {len(leads):12}  {sum(coverage(r) == 'full' for r in first):13}"
        )
        if args.show:
            for i, r in enumerate(rows, 1):
                if signal(r, cfg):
                    print(f"  {i:3} {coverage(r):10} {r.company_display} | {r.title}")
        empty += not leads
        days += 1
        if days >= args.days:
            break
    print(f"\n{days} runs, {empty} with no early-career signal among Strong + Good")
    print("Policy               Slots  Full  Snippet  Missing  Signals")
    for name, items in by_policy.items():
        counts = Counter(coverage(r) for r in items)
        print(
            f"{name:20} {len(items):5} {counts['full']:5} {counts['partial_jd']:8}"
            f" {counts['no_jd']:8} {sum(signal(r, cfg) for r in items):8}"
        )


if __name__ == "__main__":
    main()
