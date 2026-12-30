"""Local only. Read shadow rows, write preview files and optionally import private outcomes."""

import json
from dataclasses import asdict
from pathlib import Path

from veyra.digest.preview import IST, attachment, card, link, pack
from veyra.evaluate.priority import shortlist
from veyra.evaluate.proof import examples
from veyra.evaluate.requirements import sections
from veyra.store.outcomes import effective, handled
from veyra.store.receipts import new_match


def render(data):
    payload = (
        json.dumps(data, ensure_ascii=True)
        .replace("<", r"\u003c")
        .replace(">", r"\u003e")
        .replace("&", r"\u0026")
    )
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf8")
    return template.replace("__PAYLOAD__", payload)


def prepare(ranked, events, now, prior=None):
    cards = [card(r, now) for r in ranked]
    done = handled(events)
    done.update(c.group for c in cards if c.job in done)
    selected = shortlist(
        [
            r
            for r, c in zip(ranked, cards, strict=True)
            if c.job not in done and c.group not in done and c.url and new_match(c, prior or {})
        ]
    )
    lookup = {c.job: c for c in cards}
    first = [lookup[r["job"]] for r in selected]
    return cards, first


def archive(dest, ids, events):
    """Keep prior outcomes reachable even after an employer removes a posting."""
    missing = {e.job for e in effective(events)} - ids
    past = []
    for file in sorted(dest.parent.glob("*/review.json"), reverse=True):
        if not missing:
            break
        if file.parent.name >= dest.name:
            continue
        audit = json.loads(file.read_text(encoding="utf8"))
        for row in audit["audit"]:
            if row["job"] in missing:
                missing.remove(row["job"])
                past.append(
                    dict(
                        job=row["job"],
                        title=row["title"],
                        company=row["company"],
                        lane="archive",
                        location="Last seen in a previous snapshot",
                        terms="",
                        source="Archive",
                        age=audit["snapshot"][:10] + " UTC",
                        reason="Current listing status unknown.",
                        url=link(row["url"]),
                        concerns=[],
                        required=[],
                        optional=[],
                        matches=[],
                        findings=[],
                        proof=[],
                    )
                )
    return past


def details(ranked, cards, profile):
    review = []
    for row, c in zip(ranked, cards, strict=True):
        a = row["assessment"]
        proofs = []
        if c.lane != "exclude":
            content = " ".join(s for s, _ in sections(row["description"] or "", discovery=True))
            for x in examples(profile, content)[:4]:
                state = "Confirmed" if x.confirmed else "Review"
                proofs.append(f"{state} · {x.label} · {', '.join(x.topics)} — {x.text}")
        review.append(
            dict(
                **asdict(c),
                findings=[asdict(f) for f in (*a.blockers, *a.checks)],
                required=a.required,
                optional=a.optional,
                matches=a.confirmed,
                proof=proofs,
                review_skills=sorted(set(a.required) - profile.confirmed_skills()),
            )
        )
    return review


def write_preview(dest, ranked, profile, events, now, prior=None):
    cards, first = prepare(ranked, events, now, prior)
    boards = len({c.source for c in cards})
    parts = pack(first, now=now, total=len(cards), boards=boards)
    review = details(ranked, cards, profile)
    ids = {c.job for c in cards}
    past = archive(dest, ids, events)
    ids.update(c["job"] for c in past)
    data = dict(
        archive=past,
        date=now.astimezone(IST).strftime("%d %b %Y · %H:%M"),
        cards=review,
        selected=[c.job for c in first],
        history=[e.model_dump(mode="json") for e in effective(events) if e.job in ids],
        summary=f"{sum(c.lane == 'apply' for c in first)} apply first · "
        f"{sum(c.lane == 'check' for c in first)} check first",
        coverage=f"{len(cards)} India signals from {boards} boards with matches. "
        "Snapshot only. Check the employer page for availability, pay and dates.",
    )
    (dest / "morning.html").write_text(render(data), encoding="utf8")
    (dest / "telegram-preview.txt").write_text(
        "\n\n---\n\n".join(p.body.decode() for p in parts), encoding="utf8"
    )
    (dest / "opportunities.csv").write_bytes(attachment(cards).body)
    return data["selected"]
