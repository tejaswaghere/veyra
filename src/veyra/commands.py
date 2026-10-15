"""Telegram commands (HANDOFF §15 V1.1, M11): log applications from the chat instead of editing YAML.

    /applied vy_3f9a2c01d4 [note]        also /saved /oa /interview /offer /rejected; several ids are fine
    /skip vy_… [reason] [note]           reason: not_relevant | location | seniority | company | other
    /missed https://… [note]             a job you found elsewhere; the reply says whether Veyra saw it
    /undo                                cancels your last command
    /status                              the application funnel and the V1 goal
    /help

Veyra has no server, so nothing answers a command the moment you send it. `veyra telegram-sync` (the
`veyra-sync` workflow every two hours, and the start of every daily run) fetches the new messages, applies
them to `state/actions.jsonl` and replies to each one. Only messages from TELEGRAM_CHAT_ID count: the bot is
public, anyone can write to it, and other chats get no reply.

Parsing and applying (`handle`) are pure; `sync` does the I/O.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from veyra.config import VeyraConfig
from veyra.digest.render import esc
from veyra.digest.telegram import TelegramError, TelegramSender
from veyra.models import JobRecord
from veyra.reports.applications import (
    SKIP_REASONS,
    Application,
    ApplicationsError,
    funnel,
    funnel_lines,
    load_applications,
)
from veyra.reports.missed import MissedEntry, check_missed
from veyra.store.actions import (
    Event,
    append_events,
    applications_from,
    effective,
    read_events,
    read_telegram_state,
    write_telegram_state,
)
from veyra.store.jsonl_store import JobStore, find_archived, iter_archived

STATUS_COMMANDS = {
    "applied": "applied",
    "saved": "saved",
    "save": "saved",
    "oa": "oa",
    "interview": "interview",
    "offer": "offer",
    "rejected": "rejected",
    "skip": "skipped",
    "skipped": "skipped",
}
MENU = (  # registered with setMyCommands; bump MENU_VERSION when it changes
    ("applied", "vy_… [note] – you applied"),
    ("skip", "vy_… [reason] [note] – not for you"),
    ("saved", "vy_… – apply later"),
    ("oa", "vy_… – online assessment"),
    ("interview", "vy_… – interview"),
    ("offer", "vy_… – offer"),
    ("rejected", "vy_… – rejected"),
    ("missed", "url [note] – a job Veyra didn't show"),
    ("undo", "cancel your last command"),
    ("status", "applications so far"),
    ("help", "how to use the commands"),
)
MENU_VERSION = 1
_ID = re.compile(r"^(?:vy_)?([0-9a-f]{10})$", re.IGNORECASE)

HELP = """<b>Veyra commands</b>
/applied vy_3f9a2c01d4 [note]
/skip vy_… [reason] [note]   reason: not_relevant, location, seniority, company, other
/saved · /oa · /interview · /offer · /rejected  vy_…
/missed https://… [note]   a job you found elsewhere
/undo   cancel your last command
/status   applications so far

Several ids in one command are fine: <code>/applied vy_a… vy_b…</code>
Commands are applied every ~2 hours (and at the morning run); the reply comes then."""


@dataclass
class Context:
    """What a command needs to know, injected so `handle` stays pure."""

    lookup: Callable[[str], JobRecord | None]  # a stored or archived job by veyra_id
    events: list[Event]  # every event so far (grows as commands are handled)
    yaml_apps: Sequence[Application]  # data/applications.yaml
    tz: ZoneInfo
    check: Callable[[MissedEntry], tuple[str, str]] = lambda _: ("", "")  # missed → (outcome, detail)
    yaml_error: str | None = None


def _job_line(rec: JobRecord) -> str:
    return f"<b>{esc(rec.title)}</b> — {esc(rec.company_display)} ({rec.veyra_id})"


def handle(update_id: int, sent: datetime, text: str, ctx: Context) -> tuple[list[Event], str]:
    """One message → (new events, reply). The events are also appended to `ctx.events`."""
    words = text.strip().split()
    if not words or not words[0].startswith("/"):
        return [], "Send /help for the commands."
    command = words[0][1:].split("@", 1)[0].lower()  # "/Applied@VeyraBot" → "applied"
    args = words[1:]
    day = sent.astimezone(ctx.tz).date()

    def event(kind, **kw) -> Event:
        return Event(kind, update_id, sent, day, **kw)

    if command in STATUS_COMMANDS:
        status = STATUS_COMMANDS[command]
        ids = []
        while args and (m := _ID.match(args[0])):
            ids.append("vy_" + m.group(1).lower())
            args = args[1:]
        if not ids:
            return [], f"Which job? <code>/{command} vy_3f9a2c01d4</code> (the id is in the digest)."
        reason = None
        if status == "skipped" and args and args[0].lower().replace("-", "_") in SKIP_REASONS:
            reason, args = args[0].lower().replace("-", "_"), args[1:]
        note = " ".join(args) or None
        events, lines = [], []
        for job in dict.fromkeys(ids):
            rec = ctx.lookup(job)
            if rec is None:
                lines.append(f"✗ {job}: not in Veyra's state, nothing logged (check the id)")
                continue
            events.append(event("status", job=job, status=status, reason=reason, note=note))
            lines.append(f"✓ {status}{f' ({reason})' if reason else ''}: {_job_line(rec)}")
        if status == "skipped" and events and reason is None:
            lines.append(f"Tip: add a reason, e.g. <code>/skip {events[0].job} location</code>")
        ctx.events.extend(events)
        return events, "\n".join(lines)

    if command == "missed":
        if not args or not args[0].lower().startswith(("http://", "https://")):
            return [], "Which job? <code>/missed https://… [note]</code>"
        e = event("missed", url=args[0], note=" ".join(args[1:]) or None)
        ctx.events.append(e)
        outcome, detail = ctx.check(MissedEntry(e.url, found_on="telegram", date=day))
        seen = f"\nVeyra: <b>{esc(outcome)}</b>{f' — {esc(detail)}' if detail else ''}" if outcome else ""
        return [e], f"✓ missed job logged{seen}"

    if command == "undo":
        active = [e for e in effective(ctx.events) if e.kind in ("status", "missed")]
        if not active:
            return [], "Nothing to undo."
        target = active[-1].update_id
        gone = [e for e in active if e.update_id == target]
        e = event("undo", undoes=target)
        ctx.events.append(e)
        what = ", ".join(f"{g.status} {g.job}" if g.kind == "status" else f"missed {g.url}" for g in gone)
        return [e], f"↩ undone: {esc(what)}"

    if command == "status":
        apps = [*ctx.yaml_apps, *applications_from(ctx.events)]
        lines = funnel_lines(funnel(apps, lambda job: ctx.lookup(job) is not None))
        recent = [e for e in effective(ctx.events) if e.kind == "status"][-5:]
        if recent:
            lines += ["", "Last logged here:"]
            for e in reversed(recent):
                rec = ctx.lookup(e.job)
                lines.append(f"• {e.date:%d %b} {e.status}: {rec.title if rec else e.job}")
        if ctx.yaml_error:
            lines += ["", f"⚠ data/applications.yaml left out: {ctx.yaml_error}"]
        return [], esc("\n".join(lines))

    if command in ("help", "start"):
        return [], HELP
    return [], f"Unknown command /{esc(command)}. Send /help for the list."


@dataclass(frozen=True)
class SyncResult:
    updates: int  # fetched from Telegram
    handled: int  # commands from your chat, handled now
    events: int  # events written
    other_chats: int  # messages from any other chat (ignored, no reply)
    reply_failures: int


def sync(
    sender: TelegramSender, cfg: VeyraConfig, *, state_dir: Path, data_dir: Path, now: datetime
) -> SyncResult:
    """Fetch new messages, apply the commands, save events + offset, then reply.

    The state is written before any reply goes out, and Telegram drops the updates only when the *next*
    sync passes the new offset; a sync whose state was never pushed is therefore simply redone, and the
    update ids in actions.jsonl stop a command from being applied twice."""
    tstate = read_telegram_state(state_dir)
    if tstate.get("commands") != MENU_VERSION:
        try:
            sender.set_commands(MENU)
            tstate["commands"] = MENU_VERSION
        except TelegramError as e:  # the menu is a convenience: commands work without it
            print(f"telegram-sync: could not register the command menu ({e})", file=sys.stderr)

    updates = sorted(sender.get_updates(tstate.get("offset")), key=lambda u: u["update_id"])
    store = JobStore.load(state_dir)
    events = read_events(state_dir)
    done = {e.update_id for e in events}
    try:
        yaml_apps, yaml_error = load_applications(data_dir / "applications.yaml"), None
    except ApplicationsError as e:
        yaml_apps, yaml_error = [], str(e)

    def lookup(job: str) -> JobRecord | None:
        return store.get(job) or find_archived(state_dir, job)

    def check(entry: MissedEntry) -> tuple[str, str]:
        [r] = check_missed([entry], [*store, *iter_archived(state_dir)], cfg)
        return r.outcome, r.detail

    ctx = Context(lookup, events, yaml_apps, ZoneInfo(cfg.rules.digest.timezone), check, yaml_error)
    new: list[Event] = []
    replies: list[tuple[int, str]] = []
    handled = other = 0
    for u in updates:
        msg = u.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != sender.creds.chat_id:
            other += 1
            continue
        if u["update_id"] in done:  # applied by a sync whose offset never reached the state branch
            continue
        sent = datetime.fromtimestamp(msg.get("date", now.timestamp()), UTC)
        made, reply = handle(u["update_id"], sent, msg.get("text") or "", ctx)
        new += made
        handled += 1
        replies.append((msg["message_id"], reply))

    append_events(state_dir, new)
    if updates:
        tstate["offset"] = updates[-1]["update_id"] + 1
    write_telegram_state(state_dir, tstate)

    failures = 0
    for message_id, reply in replies:
        try:
            sender.send_message(reply, reply_to=message_id)
        except TelegramError as e:
            failures += 1
            print(f"telegram-sync: reply failed ({e})", file=sys.stderr)
    return SyncResult(len(updates), handled, len(new), other, failures)
