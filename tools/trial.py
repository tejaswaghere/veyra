"""Freeze paired, private shadow mornings independently of labels and delivery receipts."""

import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median

from veyra.dedupe import digest_order
from veyra.digest.preview import IST
from veyra.store.outcomes import effective, handled


def ensure_complete(folder, now, expected):
    """Only compare mornings with complete coverage of the configured board set."""
    day = now.astimezone(IST).date()
    seen = set()
    validated = set()
    for path in folder.glob("*.health.json"):
        run = json.loads(path.read_text(encoding="utf8"))
        start = datetime.fromisoformat(run["start"])
        end = datetime.fromisoformat(run["end"])
        if start.astimezone(IST).date() != day or end.astimezone(IST).date() != day:
            continue
        source = path.with_name(path.name.removesuffix(".health.json") + ".jsonl")
        if not source.exists() or start > now or not run["complete"]:
            continue
        counts = Counter()
        with source.open(encoding="utf8") as f:
            for line in f:
                raw = json.loads(line)
                if not start <= datetime.fromisoformat(raw["retrieved_at"]) <= min(end, now):
                    raise ValueError("Snapshot outside collection interval")
                counts[raw["source"]] += 1
        if counts != Counter({k: v["listed"] for k, v in run["boards"].items()}):
            raise ValueError("Snapshot counts differ from collection health")
        if seen.intersection(run["boards"]):
            raise ValueError("Multiple collections for the same board and day")
        seen.update(run["boards"])
        validated.add(source)
    for source in folder.glob("*.jsonl"):
        if source in validated:
            continue
        with source.open(encoding="utf8") as f:
            for line in f:
                if (
                    line.strip()
                    and datetime.fromisoformat(json.loads(line)["retrieved_at"]).astimezone(IST).date() == day
                ):
                    raise ValueError("Incomplete coverage for one or more snapshot files")
    if not expected or seen != expected:
        raise ValueError("Missing complete board coverage. Run without --freeze for a partial preview.")


def history(folder: Path, before=None):
    days = []
    for file in sorted(folder.glob("????-??-??.json")):
        row = json.loads(file.read_text(encoding="utf8"))
        day = datetime.fromisoformat(row["snapshot"]).astimezone(IST).date()
        if file.stem != day.isoformat():
            raise ValueError("Mismatched trial day")
        if before is None or day < before:
            days.append(row)
    return days


def previous(days):
    old = set()
    shadow = {}
    for day in days:
        for job in day["baseline"]:
            old.update((job, day["pool"][job]["group"]))
        for job in day["brief"]:
            info = day["pool"][job]
            for key in (job, info["group"]):
                if shadow.get(key) != "apply":
                    shadow[key] = info["lane"]
    return old, shadow


def baseline(rows, cfg, old, events):
    blocked = old | handled(events)
    seen = set()
    ordered = digest_order([r["record"] for r in rows if r["record"].last_eval["band"] != "below"], cfg)
    result = []
    for rec in ordered:
        group = rec.probable_duplicate_of or rec.veyra_id
        if group in seen or group in blocked or rec.veyra_id in blocked:
            continue
        result.append(rec.veyra_id)
        seen.add(group)
        if len(result) == 10:
            break
    return result


def freeze(folder, now, pool, baseline_ids, brief, *, calibration=False):
    folder.mkdir(exist_ok=True, parents=True)
    date = now.astimezone(IST).date()
    path = folder / f"{date.isoformat()}.json"
    entry = dict(
        snapshot=now.isoformat(), calibration=calibration, pool=pool, baseline=baseline_ids, brief=brief
    )
    if path.exists():
        if json.loads(path.read_text(encoding="utf8")) != entry:
            raise ValueError("Snapshot already frozen for this day")
        return
    if any(p.stem > path.stem for p in folder.glob("????-??-??.json")):
        raise ValueError("Cannot backfill frozen history")
    with path.open("x", encoding="utf8") as f:
        json.dump(entry, f, ensure_ascii=True, sort_keys=True)


def report(days, events, labels=None):
    """Applications are attributed to first observed source. No imputed outcomes."""
    labels = labels or {}
    result = {"paired_days": sum(not x["calibration"] for x in days)}
    first = {}
    for d in days:
        for job, row in d["pool"].items():
            first.setdefault(job, (datetime.fromisoformat(d["snapshot"]), row["source"]))
    result["distinct_observed"] = len(first)
    if not days:
        return result
    last = datetime.fromisoformat(days[-1]["snapshot"]).astimezone(IST).date()
    start = last - timedelta(days=6)
    week = [d for d in days if datetime.fromisoformat(d["snapshot"]).astimezone(IST).date() >= start]
    result["week_ending"] = str(last)
    result["observed_days"] = len(week)
    result["new_this_week"] = sum(t.astimezone(IST).date() >= start for t, _ in first.values())
    for name in ("baseline", "brief"):
        pairs = [(d["snapshot"], j) for d in week if not d["calibration"] for j in d[name]]
        rated = [labels[key] for key in pairs if key in labels]
        result[name] = dict(
            slots=len(pairs),
            distinct=len({j for _, j in pairs}),
            rated=len(rated),
            would_apply=rated.count(2),
            maybe=rated.count(1),
            skip=rated.count(0),
        )
    actions = effective(events)
    cohort = {job for job, (t, _) in first.items() if t.astimezone(IST).date() >= start}
    by_source = defaultdict(Counter)
    delays = []
    versions = Counter()
    reasons = Counter()
    for job in cohort:
        t, source = first[job]
        counts = by_source[source]
        counts["observed"] += 1
        outcomes = [e for e in actions if e.job == job and e.at >= t]
        counts.update(set(e.kind for e in outcomes))
        applied = min((e for e in outcomes if e.kind == "applied"), key=lambda e: e.at, default=None)
        if applied:
            delays.append((applied.at - t).total_seconds() / 3600)
            versions[applied.resume or "unspecified"] += 1
        for e in outcomes:
            if e.kind == "rejected" and e.note:
                reasons[e.note] += 1
    result.update(
        cohort_by_source=by_source,
        median_hours_to_application=round(median(delays), 1) if delays else None,
        resume_versions=versions,
        rejection_notes=reasons,
    )
    return result
