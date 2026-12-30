"""Private application history. No intent, preview or link click counts as an application."""

import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, Field, ValidationError

from veyra.candidate import PrivateModel
from veyra.clock import Clock, SystemClock


class Outcome(PrivateModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,80}$")
    job: str = Field(pattern=r"^vy_[a-zA-Z0-9_-]{1,64}$")
    at: AwareDatetime
    kind: Literal[
        "saved", "skipped", "applied", "assessment", "interview", "rejected", "offer", "expired", "undo"
    ]
    note: str = Field(default="", max_length=500)
    resume: str = Field(default="", max_length=128)
    undoes: str = Field(default="", max_length=80)


def effective(events):
    active = {}
    seen = set()
    for event in events:
        if event.id in seen or (event.kind != "applied" and event.resume):
            raise ValueError("Duplicate event or misplaced resume version")
        seen.add(event.id)
        if event.kind == "undo":
            target = active.pop(event.undoes, None)
            if not target or target.job != event.job or target.at > event.at:
                raise ValueError("Invalid undo")
        elif not event.undoes:
            active[event.id] = event
        else:
            raise ValueError("Unexpected undo reference")
    return list(active.values())


def parse(path: Path, known: set[str], clock: Clock | None = None):
    events = []
    now = (clock or SystemClock()).now()
    if path.stat().st_size > 5_000_000:
        raise ValueError("Oversize export")
    for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = Outcome.model_validate_json(line)
            if event.job not in known or event.at > now + timedelta(minutes=5):
                raise ValueError
        except (ValidationError, ValueError):
            raise ValueError(f"Invalid private event on line {n}") from None
        events.append(event)
    return events


def ledger(path: Path, additions=()):
    """Single transaction per import. Existing IDs may be replayed but cannot change."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
        db.execute("BEGIN IMMEDIATE")
        records = dict(db.execute("SELECT id,body FROM events ORDER BY rowid"))
        for event in additions:
            body = event.model_dump_json()
            if event.id in records:
                if body != records[event.id]:
                    raise ValueError("Conflicting event already recorded")
                continue
            db.execute("INSERT INTO events VALUES (?,?)", (event.id, body))
            records[event.id] = body
        events = [Outcome.model_validate_json(v) for v in records.values()]
        effective(events)
        return events


def totals(events):
    unique = {(event.kind, event.job) for event in effective(events)}
    return dict(Counter(kind for kind, _ in sorted(unique)))


def handled(events):
    return {event.job for event in effective(events) if event.kind != "saved"}


def import_file(root: Path, path: Path):
    known = set()
    for folder in ("shadow", "opportunities"):
        for audit in (root / folder).glob("*/review.json"):
            known.update(row["job"] for row in json.loads(audit.read_text(encoding="utf8"))["audit"])
    return ledger(root / "outcomes.sqlite3", parse(path, known))
