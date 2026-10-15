"""Your actions on jobs, from Telegram commands (M11): `state/actions.jsonl` on the `veyra-state` branch.

    state/actions.jsonl      one event per line, append-only, in the order the commands arrived
    state/telegram.json      {"offset": next getUpdates offset, "commands": version of the registered menu}

An event is one of
    status  {job, status, reason?, note?}  a job's new status (like a data/applications.yaml entry)
    missed  {url, note?}                   a job found elsewhere (like a data/missed.yaml entry)
    undo    {undoes}                       cancels every event of the command with that update_id

Each event keeps the Telegram `update_id` of the command that made it, so a command that is fetched twice
(say the state push failed after a sync) is applied once. Undo is an event too: nothing is ever rewritten.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from veyra.reports.applications import Application
from veyra.reports.missed import MissedEntry
from veyra.store.jsonl_store import _atomic_write, _dumps, _iso, _parse_dt

ACTIONS_FILE = "actions.jsonl"
TELEGRAM_FILE = "telegram.json"

Kind = Literal["status", "missed", "undo"]


@dataclass(frozen=True)
class Event:
    kind: Kind
    update_id: int
    at: datetime  # when the command was sent (UTC)
    date: date  # its date in the digest timezone
    job: str | None = None
    status: str | None = None
    reason: str | None = None
    note: str | None = None
    url: str | None = None
    undoes: int | None = None


def _to_dict(e: Event) -> dict[str, Any]:
    d = asdict(e) | {"at": _iso(e.at), "date": e.date.isoformat()}
    return {k: v for k, v in d.items() if v is not None}


def _from_dict(d: dict[str, Any]) -> Event:
    return Event(**(d | {"at": _parse_dt(d["at"]), "date": date.fromisoformat(d["date"])}))


def read_events(state_dir: Path | str) -> list[Event]:
    path = Path(state_dir) / ACTIONS_FILE
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as fh:
        return [_from_dict(json.loads(line)) for line in fh if line.strip()]


def append_events(state_dir: Path | str, events: Iterable[Event]) -> None:
    new = "".join(_dumps(_to_dict(e)) + "\n" for e in events)
    if not new:
        return
    path = Path(state_dir) / ACTIONS_FILE
    old = path.read_bytes() if path.exists() else b""
    _atomic_write(path, old + new.encode("utf-8"))


def effective(events: Sequence[Event]) -> list[Event]:
    """The status and missed events still in force: undo events and the commands they undid are dropped."""
    undone = {e.undoes for e in events if e.kind == "undo"}
    return [e for e in events if e.kind != "undo" and e.update_id not in undone]


def applications_from(events: Sequence[Event]) -> list[Application]:
    return [
        Application(e.job, e.status, e.date, e.reason, e.note)
        for e in effective(events)
        if e.kind == "status" and e.job and e.status
    ]


def missed_from(events: Sequence[Event]) -> list[MissedEntry]:
    return [
        MissedEntry(e.url, found_on="telegram", date=e.date)
        for e in effective(events)
        if e.kind == "missed" and e.url
    ]


def read_telegram_state(state_dir: Path | str) -> dict[str, Any]:
    path = Path(state_dir) / TELEGRAM_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def write_telegram_state(state_dir: Path | str, state: dict[str, Any]) -> None:
    _atomic_write(Path(state_dir) / TELEGRAM_FILE, (_dumps(state) + "\n").encode("utf-8"))
