"""Build a blind local review from one day of employer snapshots. No network or delivery."""

import argparse
import hashlib
import html
import json
import re
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from v2_replay import load_labels
from veyra.candidate import load_candidate
from veyra.config import load_config
from veyra.digest.preview import link
from veyra.evaluate.shadow import assess
from veyra.evidence import EvidencePool, read_snapshots
from veyra.normalize.posting import normalize_posting
from veyra.pilot import Discovery, Pilot

LOCAL = ZoneInfo("Asia/Kolkata")
ROOT = Path(".private")
DATA = re.compile(r"\b(ai|ml|data|analytics|nlp|machine learning|genai|llm)\b", re.I)
DEV = re.compile(r"\b(software|developer|sde|backend|back.end|graduate|platform|full.stack)\b", re.I)
SENIOR = re.compile(r"\b(senior|sr|staff|manager|lead|principal|director|iii|iv|head)\b", re.I)


def group(job, a):
    title = job.raw.title
    if job.is_internship and DATA.search(title):
        return "data_intern"
    if (
        DEV.search(title)
        and not SENIOR.search(title)
        and (
            job.is_internship
            or a.lane != "exclude"
            or re.search(r"\b(associate|graduate|junior|i|trainee)\b", title, re.I)
        )
    ):
        return "software"
    if a.lane != "exclude":
        return "uncertain"
    if not DEV.search(title) and (
        job.is_internship
        or DATA.search(title)
        or re.search(r"\b(analyst|security|solutions|support)\b", title, re.I)
    ):
        return "adjacent"
    return "filtered"


def sample(rows):
    # Prefer student opportunities and vary employers within each stratum.
    counts = Counter()
    seen = set()
    result = []
    for _ in range(40):
        options = [r for r in rows if (r["company"], r["title"].casefold()) not in seen]
        if not options:
            break

        def priority(r):
            return (
                counts[r["group"]] >= 8,
                counts[r["group"]],
                r["lane"] not in ("apply", "check"),
                not r["student"],
                bool(SENIOR.search(r["title"])),
                not (
                    DATA.search(r["title"])
                    or DEV.search(r["title"])
                    or re.search(r"engineer|analyst|security", r["title"], re.I)
                ),
                counts[("company", r["company"])],
                hashlib.sha256(r["job"].encode()).digest(),
            )

        chosen = min(options, key=priority)
        result.append(chosen)
        counts[chosen["group"]] += 1
        counts["company", chosen["company"]] += 1
        seen.add((chosen["company"], chosen["title"].casefold()))
    return result


def build(day, *, entire=False, as_of=None, discovery=False, experimental=False):
    raws = [
        r
        for r in read_snapshots(ROOT / ("discovery" if discovery else "pilot"))
        if (day is None or r.retrieved_at.astimezone(LOCAL).date() == day)
        and (as_of is None or r.retrieved_at <= as_of)
    ]
    if not raws:
        raise SystemExit("No snapshots for this date.")
    now = max(r.retrieved_at for r in raws)
    day = now.astimezone(LOCAL).date()
    cfg = Pilot.load().configure(load_config("config"), day)
    if discovery:
        cfg = Discovery.load().configure(cfg)
    profile = load_candidate(ROOT / "candidate.yaml")
    pool = EvidencePool.replay(
        (r for r in raws if r.retrieved_at.astimezone(LOCAL).date() == day), cfg, as_of=now
    )
    rows = []
    for vid, r in pool.best.items():
        job = normalize_posting(r, cfg)
        if not (any(loc.country == "India" for loc in job.locations) or r.extra.get("country") == "IN"):
            continue
        a = assess(job, profile, cfg, now=now, discovery=discovery or experimental)
        rows.append(
            dict(
                job=vid,
                run_at=now.isoformat(),
                company=r.company_name or r.company_id or r.source,
                title=r.title,
                location=" / ".join(r.locations_raw),
                description=r.description_text or "",
                url=link(r.url),
                partial=r.description_is_partial,
                student=job.is_internship,
                group=group(job, a),
                lane=a.lane,
                checks=a.checks,
                assessment=a,
                record=pool.store.get(vid),
                normalized=job,
            )
        )
    print(day, len(pool.best), "unique", len(rows), "India signals", dict(Counter(r["lane"] for r in rows)))
    return (rows, cfg, now) if entire else sample(rows)


def render(rows):
    fields = ("job", "run_at", "company", "title", "location", "description", "url", "partial")
    public = [{k: r[k] for k in fields} for r in rows]
    data = (
        json.dumps(public, ensure_ascii=True)
        .replace("<", r"\u003c")
        .replace(">", r"\u003e")
        .replace("&", r"\u0026")
    )
    return Path(__file__).with_name("calibration.html").read_text(encoding="utf8").replace("__ROWS__", data)


def brief(rows):
    esc = html.escape
    parts = [
        "<!doctype html><meta charset=utf-8><meta name=referrer content=no-referrer>"
        "<title>Verification queue</title>",
        "<style>body{font:17px/1.55 system-ui;max-width:48rem;margin:4rem auto;"
        "padding:1rem;color:#123044}h2{margin-top:2rem;border-top:1px solid #bbb;padding-top:1rem}"
        "a{color:#04685a}</style>",
        "<h1>Verification queue</h1><p>Snapshot "
        + esc(rows[0]["run_at"])
        + ". Check the live posting, pay and dates before applying. "
        "These are automated flags. No application has been submitted.</p>",
    ]
    for r in rows:
        if r["lane"] not in {"check", "apply"}:
            continue
        title = esc(r["company"] + " · " + r["title"])
        if r["url"]:
            title = f'<a href="{esc(r["url"])}" rel="noreferrer">{title}</a>'
        parts.append(f"<h2>{title}</h2><p>{esc(r['location'])}</p>")
        seen = set()
        for item in r["checks"]:
            if item.evidence in seen:
                continue
            seen.add(item.evidence)
            parts.append(
                f"<p><b>{esc(item.code.replace('_', ' ').capitalize())}</b> &nbsp; {esc(item.evidence)}</p>"
            )
    return "\n".join(parts)


def report(rows, path):
    labels = load_labels(path)
    keys = {(r["run_at"], r["job"]) for r in rows}
    if labels.keys() - keys:
        raise ValueError("Unknown review item. Check snapshot date and cohort.")
    print(len(labels), "reviewed of", len(rows))
    for lane in ("apply", "check", "discovery", "exclude"):
        subset = [labels.get((r["run_at"], r["job"])) for r in rows if r["lane"] == lane]
        print(
            lane,
            "would apply",
            subset.count(2),
            "maybe",
            subset.count(1),
            "skip",
            subset.count(0),
            "unknown",
            subset.count(None),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat, help="IST snapshot day, latest by default")
    parser.add_argument("--labels", type=Path)
    args = parser.parse_args()
    if args.labels:
        labels = load_labels(args.labels)
        stamps = {stamp for stamp, _ in labels}
        if len(stamps) != 1:
            parser.error("Expected one snapshot timestamp")

        cutoff = datetime.fromisoformat(stamps.pop())
        rows, _, _ = build(args.day, entire=True, as_of=cutoff)
        report([r for r in rows if (r["run_at"], r["job"]) in labels], args.labels)
        return
    rows = build(args.day)
    if not rows:
        parser.error("No India matches.")
    print("Review mix", dict(Counter(r["group"] for r in rows)))
    for name, body in [("review", render(rows)), ("checks", brief(rows))]:
        (ROOT / f"{name}.html").write_text(body, encoding="utf8")


if __name__ == "__main__":
    main()
