"""Build the local opportunity desk from same-day snapshots without touching the comparison."""

import argparse
import json
import re
from collections import Counter
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from calibrate import ROOT, build
from morning import archive, details, render
from shadow_review import ordered
from trial import history, previous
from veyra.candidate import load_candidate
from veyra.digest.preview import IST, attachment, card, clip
from veyra.evaluate.requirements import sections
from veyra.reports.applications import load_applications
from veyra.store.outcomes import effective, handled, import_file, ledger

PROGRAM = re.compile(r"\b(?:graduate|leadership|rotational) (?:development )?program(?:me)?\b", re.I)


def highlights(rows, now, done, prior, expanded):
    """Resurface active leads separately from the daily deduplicated notification plan."""
    done = done | {r["record"].probable_duplicate_of for r in rows if r["job"] in done}
    cards = []
    programs = []
    active = []
    seen = set()
    for r in rows:
        c = card(r, now)
        raw = r["normalized"].raw
        if c.reason in {"AI / data", "Software", "Other"}:
            duty = next(
                (
                    s
                    for s, part in sections(raw.description_text or "", discovery=True)
                    if part == "body"
                    and re.match(
                        r"^(?:.{1,32}:\s*)?(?:you (?:will|would)|as (?:a|an) |"
                        r"build|implement|develop|design|prepare|analy[sz]e|train)\b",
                        s,
                        re.I,
                    )
                ),
                None,
            )
            if duty:
                c = replace(c, reason=clip(duty, 255))
        concerns = []
        is_program = PROGRAM.search(c.title)
        if raw.published_at and now - raw.published_at > timedelta(days=90):
            concerns.append("Posted over 90 days ago. Confirm intake is active.")
        if is_program:
            concerns.append("Verify graduation window and joining date")
        if r["normalized"].is_internship and not r["record"].last_eval.get("salary_display"):
            concerns.append("Confirm monthly stipend and start date")
        if concerns:
            c = replace(
                c,
                lane="check" if c.lane == "apply" else c.lane,
                concerns=tuple(dict.fromkeys([*concerns, *c.concerns])),
            )
        cards.append(c)
        if c.lane == "exclude" or not c.url or {c.job, c.group} & (done | seen):
            continue
        if is_program:
            programs.append(c.job)
        if c.lane in {"check", "apply"}:
            active.append(c)
        seen.add(c.group)
    active.sort(
        key=lambda c: (
            c.lane != "apply",
            c.job in prior or c.group in prior,
            any("90 days" in f for f in c.concerns),
            c.source not in expanded,
        )
    )
    return cards, active[:10], programs


def gaps(rows, profile):
    """Quantify evidence gaps in related roles without inferring absent skills from silence."""
    candidates = []
    for row in rows:
        p = row["priority"]
        a = row["assessment"]
        if p.lane == "exclude" or p.cautions or p.domain == "Other":
            continue
        if any(f.code in {"multi_level_title", "technical_scope", "entry_level_unknown"} for f in a.checks):
            continue
        unknown = sorted(set(a.required) - profile.confirmed_skills())
        absent = {
            k.casefold() for k, v in profile.skills.items() if v.review == "confirmed" and v.state == "absent"
        }
        candidates.append(
            dict(
                job=row["job"],
                required=a.required,
                preferred=a.optional,
                verify=unknown,
                confirmed_absent=sorted(set(unknown) & absent),
                alternatives=any(f.code == "skill_alternatives" for f in a.checks),
            )
        )
    counts = Counter(term for r in candidates for term in r["verify"])
    return dict(roles=len(candidates), unverified_mentions=dict(counts.most_common()), jobs=candidates)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat)
    parser.add_argument("--import-events", type=Path)
    args = parser.parse_args()
    base, _, first = build(args.day, entire=True, experimental=True)
    day = first.astimezone(IST).date()
    extra, _, last = build(day, entire=True, discovery=True)
    now = max(first, last)
    profile = load_candidate(ROOT / "candidate.yaml")
    events = (
        import_file(ROOT, args.import_events) if args.import_events else ledger(ROOT / "outcomes.sqlite3")
    )
    done = handled(events)
    done.update(
        a.job for a in load_applications("data/applications.yaml") if a.status != "saved" and a.date <= day
    )
    _, prior = previous(history(ROOT / "trial", day))
    rows = ordered([*base, *extra], profile, now)
    if len({r["job"] for r in rows}) != len(rows):
        parser.error("Overlapping cohorts. Check discovery employers.")
    expanded = {r["normalized"].raw.source for r in extra}
    cards, active, programs = highlights(rows, now, done, prior, expanded)
    selected = [c.job for c in active]
    info = details(rows, cards, profile)
    for c, item in zip(cards, info, strict=True):
        item["reminder"] = (
            "Previously surfaced · still listed"
            if c.job in prior or c.group in prior
            else "Exploratory board"
            if c.source in expanded
            else "Comparison board"
        )
    positions = {key: i for i, key in enumerate(selected)}
    info.sort(key=lambda r: positions.get(r["job"], len(selected)))
    dest = ROOT / "opportunities" / day.isoformat()
    dest.mkdir(parents=True, exist_ok=True)
    ids = {c.job for c in cards}
    past = archive(dest, ids, events)
    ids.update(r["job"] for r in past)
    data = dict(
        title="Open opportunities",
        evidence=gaps(rows, profile),
        date=now.astimezone(IST).strftime("%d %b %Y · %H:%M"),
        summary=f"{len(active)} active leads · {len(programs)} programs to investigate",
        coverage="Includes earlier leads still listed and experimental boards. Check employer dates and "
        "eligibility before applying. This is a snapshot, separate from the morning alert.",
        selected=selected,
        programs=programs,
        cards=info,
        archive=past,
        history=[e.model_dump(mode="json") for e in effective(events) if e.job in ids],
    )
    audit = dict(
        snapshot=now.isoformat(),
        selected=selected,
        programs=programs,
        skills=gaps(rows, profile),
        audit=[dict(job=c.job, title=c.title, company=c.company, url=c.url, lane=c.lane) for c in cards],
    )
    page = render(data)
    (dest / "review.json").write_text(json.dumps(audit, indent=2), encoding="utf8")
    (dest / "index.html").write_text(page, encoding="utf8")
    (dest / "opportunities.csv").write_bytes(attachment(cards).body)
    if not any(p.is_dir() and p.name > dest.name for p in dest.parent.iterdir()):
        (ROOT / "opportunities.html").write_text(page, encoding="utf8")
    print(day, len(active), "active", len(programs), "programs", len(cards), "India signals")


if __name__ == "__main__":
    main()
