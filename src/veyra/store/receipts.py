"""Durable per-part receipts. One private database per recipient and transport.

A failed response is not proof of non-delivery. A crash or an ambiguous response
leaves a pending part requiring explicit reconciliation before any retry.
"""

import hashlib
import json
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing, contextmanager
from pathlib import Path

from veyra.digest.preview import Part


class UncertainDelivery(RuntimeError):
    pass


class RejectedDelivery(RuntimeError):
    """Only for a definite refusal by the transport before acceptance."""


@contextmanager
def receipts(path: Path):
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS batches(batch TEXT PRIMARY KEY, fingerprint TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS parts(
            batch TEXT, seq INTEGER, status TEXT NOT NULL, remote INTEGER, visible TEXT NOT NULL,
            PRIMARY KEY (batch, seq));
        """)
        yield db


def prepare(db, batch: str, parts: Sequence[Part]):
    payload = []
    seen = set()
    for part in parts:
        if part.kind not in {"message", "csv"} or (part.kind == "csv" and part.visible):
            raise ValueError("Invalid part")
        for job, group, lane in part.visible:
            if group in seen or job in seen or lane not in {"check", "apply"}:
                raise ValueError("Duplicate or invalid entry")
            seen.update([job, group])
        payload.append([part.kind, hashlib.sha256(part.body).hexdigest(), part.visible])
    if not batch or not payload:
        raise ValueError("Empty plan")
    fingerprint = hashlib.sha256(json.dumps(payload).encode()).hexdigest()
    with db:
        inserted = db.execute("INSERT OR IGNORE INTO batches VALUES (?,?)", (batch, fingerprint))
        if inserted.rowcount:
            db.executemany(
                "INSERT INTO parts VALUES (?,?,'ready',NULL,?)",
                [(batch, i, json.dumps(p.visible)) for i, p in enumerate(parts)],
            )
        elif db.execute("SELECT fingerprint FROM batches WHERE batch=?", (batch,)).fetchone() != (
            fingerprint,
        ):
            raise ValueError("Plan changed. Resume the original batch.")


def reconcile(db, batch: str, index: int, remote: int | None):
    """Provide a confirmed message ID, or None only after confirming nothing was sent."""
    if remote is not None and (type(remote) is not int or remote <= 0):
        raise ValueError("Invalid message ID")
    with db:
        result = db.execute(
            """UPDATE parts SET status=?,remote=?
        WHERE batch=? AND seq=? AND status='pending'""",
            ("sent" if remote else "ready", remote, batch, index),
        )
        if not result.rowcount:
            raise ValueError("Part is not pending")


def dispatch(db, batch: str, parts: Sequence[Part], send: Callable[[Part], int]):
    prepare(db, batch, parts)
    for i, part in enumerate(parts):
        with db:
            claim = db.execute(
                "UPDATE parts SET status='pending' WHERE batch=? AND seq=? AND status='ready'", (batch, i)
            )
            if not claim.rowcount:
                if db.execute("SELECT status FROM parts WHERE batch=? AND seq=?", (batch, i)).fetchone() == (
                    "sent",
                ):
                    continue
                raise UncertainDelivery("Pending part requires reconciliation")
        try:
            remote = send(part)
        except RejectedDelivery:
            reconcile(db, batch, i, None)
            raise RejectedDelivery("Transport rejected part") from None
        except Exception:
            raise UncertainDelivery("Check delivery before retrying") from None
        if type(remote) is not int or remote <= 0:
            raise UncertainDelivery("No acknowledgement")
        reconcile(db, batch, i, remote)


def delivered(db):
    levels = {}
    for (entries,) in db.execute("SELECT visible FROM parts WHERE status='sent'"):
        for job, group, lane in json.loads(entries):
            for key in (job, group):
                if levels.get(key) != "apply":
                    levels[key] = lane
    return levels


def new_match(card, history):
    """Allow a prior Check to reappear once with affirmative eligibility evidence."""
    levels = {history.get(k) for k in (card.job, card.group)} - {None}
    return not levels or (levels == {"check"} and card.lane == "apply")
