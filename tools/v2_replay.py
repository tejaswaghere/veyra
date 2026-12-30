"""Offline paired replay. Output aggregates only. See docs/V2_MASTER_PLAN.md."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime
from math import log2
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

from veyra.config import load_config

GRADES = {"skip": 0, "maybe": 1, "would_apply": 2}


def load_labels(path: Path | None) -> dict[tuple[str, str], int]:
    """One explicit judgement per run timestamp and stable job ID. Never echo input."""
    labels = {}
    if path is None:
        return labels
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        try:
            item = json.loads(line)
            key = item["run_at"], item["job"]
            if key in labels or not all(isinstance(x, str) and x for x in key):
                raise ValueError
            labels[key] = GRADES[item["intent"]]
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"Invalid or duplicate judgement on line {number}") from None
    return labels


def dcg(grades: list[int]) -> float:
    return sum((2**grade - 1) / log2(rank + 2) for rank, grade in enumerate(grades[:10]))


def metrics(order: list[str], grades: dict[str, int]) -> dict[str, float]:
    """Only compute metrics with known denominators. Short lists use actual slots."""
    if len(order) != len(set(order)):
        raise ValueError("Duplicate job in pool")
    result = {}
    for k in (5, 10):
        top = order[:k]
        if top and all(job in grades for job in top):
            result[f"precision@{k}"] = mean(grades[job] == 2 for job in top)
    if order and all(job in grades for job in order):
        values = [grades[job] for job in order]
        ideal = dcg(sorted(values, reverse=True))
        if ideal:
            result["ndcg@10"] = dcg(values) / ideal
        if values.count(2):
            result["recall@10"] = values[:10].count(2) / values.count(2)
    return result


def snapshots(ref: str, days: int):
    from audit_shortlist import git

    tip = git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    history = git("rev-list", "--first-parent", tip, "--", "state/runs.jsonl").decode().splitlines()
    seen = set()
    for rev in history:
        lines = git("show", f"{rev}:state/runs.jsonl").splitlines()
        if not lines:
            continue
        run = json.loads(lines[-1])
        stamp = run["run_at"]
        if not run["sent"] or run["baseline"] or stamp in seen:
            continue
        seen.add(stamp)
        yield rev, run
        if len(seen) == days:
            return


def source_summary(history: list[tuple[str, dict]]) -> dict[str, Counter]:
    """Historical run counters. Retrievals and new non-rejects are different measures."""
    groups = {}
    for _, run in history:
        for source, stats in run["sources"].items():
            group = groups.setdefault(source.split(":")[0], Counter())
            group[stats["status"]] += 1
            group["retrieved"] += stats["retrieved"]
            group["new_non_reject"] += stats["new"]
    return groups


def main() -> None:
    from audit_shortlist import coverage, replay, signal

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="origin/veyra-state")
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--labels", type=Path)
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days must be positive")
    cfg = load_config("config")
    labels = load_labels(args.labels)
    matched = 0
    totals = {"saved": Counter(), "evidence_first": Counter()}
    paired = {}
    origins = Counter()
    config_matches = 0
    history = list(snapshots(args.ref, args.days))
    if not history:
        parser.error("No successful non-baseline runs")
    for rev, run in history:
        stamp = run["run_at"]
        rows = replay(rev, run, cfg)
        origins.update(r.sources[0].source.split(":")[0] for r in rows)
        config_matches += sum(r.last_eval.get("config_hash") == cfg.config_hash for r in rows)
        trial = sorted(rows, key=lambda r: (not signal(r, cfg), coverage(r) != "full"))
        grades = {r.veyra_id: labels[stamp, r.veyra_id] for r in rows if (stamp, r.veyra_id) in labels}
        matched += len(grades)
        scores = []
        for name, order in zip(totals, (rows, trial), strict=True):
            counts = totals[name]
            counts["pool"] += len(order)
            counts["slots"] += len(order[:10])
            for r in order[:10]:
                counts[coverage(r)] += 1
                counts["signal"] += int(signal(r, cfg))
                counts["full_and_signal"] += int(signal(r, cfg) and coverage(r) == "full")
                counts["reviewed"] += int(r.veyra_id in grades)
            scores.append(metrics([r.veyra_id for r in order], grades))
        a, b = scores
        for metric in sorted(a.keys() & b.keys()):
            paired.setdefault(metric, []).append((a[metric], b[metric]))
    zone = ZoneInfo(cfg.rules.digest.timezone)
    dates = [datetime.fromisoformat(run["run_at"]).astimezone(zone).date() for _, run in history]
    print(len(history), "runs", dates[-1], "through", dates[0], zone)
    print("Newest replayed commit", history[0][0])
    print("Strong + Good by first source", dict(origins), "current config matches", config_matches)
    for source, summary in sorted(source_summary(history).items()):
        print(source, dict(summary))
    for name, counts in totals.items():
        print(name, dict(counts))
    print("Matched labels", matched, "of", len(labels))
    if not paired:
        print("No comparable judged metrics available")
    for metric, pairs in paired.items():
        print(
            metric, "paired runs", len(pairs), "saved / trial", *(mean(x) for x in zip(*pairs, strict=True))
        )


if __name__ == "__main__":
    main()
