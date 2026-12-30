"""Replay a rated snapshot offline. Labels are only consumed for evaluation, never ordering."""

import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from calibrate import LOCAL, ROOT, build, render
from morning import prepare, write_preview
from trial import baseline, ensure_complete, freeze, history, previous, report
from v2_replay import GRADES, dcg, load_labels, metrics
from veyra.candidate import load_candidate
from veyra.dedupe import digest_order
from veyra.evaluate.priority import priority, shortlist
from veyra.reports.applications import load_applications
from veyra.store.outcomes import import_file, ledger, totals


def cohort(labels, rows, context=None):
    keys = {(r["run_at"], r["job"]) for r in rows}
    if not labels or labels.keys() - keys or len({k[0] for k in labels}) != 1:
        raise ValueError("Expected ratings from one matching snapshot.")
    grades = {job: g for (_, job), g in labels.items()}
    updated = grades.copy()
    if context:
        seen = set()
        for decision in context["decisions"]:
            job = decision["job"]
            if (context["run_at"], job) not in labels or job in seen or decision["interest"] not in GRADES:
                raise ValueError("Unexpected follow-up decision.")
            seen.add(job)
            updated[job] = GRADES[decision["interest"]]
    return grades, updated


def ordered(rows, profile, now):
    for r in rows:
        r["priority"] = priority(r["normalized"], r["assessment"], profile, now=now)
    return sorted(rows, key=lambda r: r["priority"].key)


def compare(rows, cfg, grades):
    rated = [r for r in rows if r["job"] in grades]
    baseline = digest_order([r["record"] for r in rated if r["record"].last_eval["band"] != "below"], cfg)
    v1 = [rec.veyra_id for rec in baseline]
    v2 = [r["job"] for r in rated if r["priority"].lane != "exclude"]
    result = {}
    for name, ids in (("v1", v1), ("shadow", v2)):
        # A rejected positive stays in the denominator, never receives a recommendation slot.
        result[name] = metrics(ids, grades)
        if len(ids) < 10:
            result[name].pop("precision@10", None)
        if len(ids) < 5:
            result[name].pop("precision@5", None)
        if 2 in grades.values():
            result[name]["recall@10"] = sum(grades[k] == 2 for k in ids[:10]) / list(grades.values()).count(2)
        ideal = dcg(sorted(grades.values(), reverse=True))
        if ideal:
            result[name]["ndcg@10"] = dcg([grades[k] for k in ids[:10]]) / ideal
        result[name]["reviewed_candidates"] = len(ids)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--context", type=Path)
    parser.add_argument("--day", type=datetime.fromisoformat)
    parser.add_argument("--import-events", type=Path)
    parser.add_argument("--freeze", action="store_true", help="Record this day locally for comparison")
    args = parser.parse_args()
    if args.context and not args.labels:
        parser.error("Follow-up requires ratings")
    labels = load_labels(args.labels)
    if args.labels and len({k[0] for k in labels}) != 1:
        parser.error("Use one non-empty snapshot")
    now = datetime.fromisoformat(next(iter(labels))[0]) if labels else None
    day = args.day.date() if args.day else now.astimezone(LOCAL).date() if now else None
    rows, cfg, now = build(day, entire=True, as_of=now)
    profile = load_candidate(ROOT / "candidate.yaml")
    ranked = ordered(rows, profile, now)
    selected = shortlist(ranked)
    print("Priority lanes", dict(Counter(r["priority"].lane for r in ranked)))
    print("Shortlist", len(selected))
    result = {"snapshot": now.isoformat(), "selected": [r["job"] for r in selected]}
    if labels:
        context = json.loads(args.context.read_text(encoding="utf8")) if args.context else None
        grades, updated = cohort(labels, ranked, context)
        for name, truth in [("initial", grades), ("followup", updated)]:
            if name == "followup" and not context:
                continue
            result[name] = compare(ranked, cfg, truth)
            print(name, result[name])
            print("Selected grades", dict(Counter(truth.get(r["job"], "unrated") for r in selected)))
    result["audit"] = [
        dict(
            job=r["job"],
            title=r["title"],
            company=r["company"],
            url=r["url"],
            lane=r["priority"].lane,
            cautions=r["priority"].cautions,
            evidence=r["priority"].evidence,
            confirmed_matches=r["priority"].matches,
            deadline=r["priority"].deadline,
            required=r["assessment"].required,
            optional=r["assessment"].optional,
            findings=[
                dict(code=x.code, evidence=x.evidence) for x in (*r["checks"], *r["assessment"].blockers)
            ],
            checks=[f.code for f in r["checks"]],
            exclusions=[f.code for f in r["assessment"].blockers],
        )
        for r in ranked
    ]
    dest = ROOT / "shadow" / now.strftime("%Y%m%dT%H%M%SZ")
    dest.mkdir(exist_ok=True, parents=True)
    events = (
        import_file(ROOT, args.import_events) if args.import_events else ledger(ROOT / "outcomes.sqlite3")
    )
    folder = ROOT / "trial"
    prior_days = history(folder, now.astimezone(LOCAL).date())
    old, prior = previous(prior_days)
    tracked = {
        a.job
        for a in load_applications("data/applications.yaml")
        if a.status != "saved" and a.date <= now.astimezone(LOCAL).date()
    }
    for row in ranked:
        if row["job"] in tracked:
            tracked.add(row["record"].probable_duplicate_of or row["job"])
    prior.update(dict.fromkeys(tracked, "apply"))
    result["baseline_ids"] = baseline(ranked, cfg, old | tracked, events)
    if args.freeze:
        if not labels:
            expected = {
                f"{c.source.type}:{c.id}"
                for c in cfg.sources.companies
                if c.enabled and c.source.type in {"greenhouse", "ashby", "lever"}
            }
            ensure_complete(ROOT / "pilot", now, expected)
        cards, first = prepare(ranked, events, now, prior)
        freeze(
            folder,
            now,
            {c.job: dict(group=c.group, lane=c.lane, source=c.source) for c in cards},
            result["baseline_ids"],
            [c.job for c in first],
            calibration=bool(labels),
        )
    result["brief_ids"] = write_preview(dest, ranked, profile, events, now, prior)
    known = history(folder)
    if known:
        observations = {}
        for day_record in known:
            stamp_day = datetime.fromisoformat(day_record["snapshot"]).astimezone(LOCAL).date()
            ratings = folder / (str(stamp_day) + "-ratings.jsonl")
            if ratings.exists():
                data = load_labels(ratings)
                if any(
                    stamp != day_record["snapshot"] or job not in day_record["pool"] for stamp, job in data
                ):
                    raise ValueError("Mismatched private trial ratings")
                observations.update(data)
        (folder / "weekly.json").write_text(
            json.dumps(report(known, events, observations), indent=2), encoding="utf8"
        )
    if args.freeze and not labels:
        selected_ids = set(result["baseline_ids"] + result["brief_ids"])
        if selected_ids:
            paired = [r for r in ranked if r["job"] in selected_ids]
            paired.sort(key=lambda r: hashlib.sha256((r["job"] + r["run_at"]).encode()).digest())
            (dest / "paired-review.html").write_text(render(paired), encoding="utf8")
    result["activity"] = totals(events)
    print("Private brief", len(result["brief_ids"]), "jobs")
    (dest / "review.json").write_text(json.dumps(result, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
