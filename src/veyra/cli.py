"""Command-line entry point: validate-config (M0), explain (M2/M3), probe (M4), run + telegram-test (M6)."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from veyra.config.loader import ConfigError, load_config
from veyra.config.validate import summarize


def _cmd_validate_config(args: argparse.Namespace) -> int:
    try:
        cfg = load_config(args.config_dir)
    except ConfigError as e:
        print(f"Config invalid ({len(e.errors)} error(s)):", file=sys.stderr)
        for err in e.errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    for line in summarize(cfg):
        print(line)
    return _validate_data(args.data_dir)


def _validate_data(data_dir: Path) -> int:
    """data/applications.yaml and data/missed.yaml are edited by hand: CI checks them on every push."""
    from veyra.reports.applications import ApplicationsError, load_applications
    from veyra.reports.missed import MissedError, load_missed

    failed = 0
    for name, load, error in (
        ("applications.yaml", load_applications, ApplicationsError),
        ("missed.yaml", load_missed, MissedError),
    ):
        try:
            n = len(load(data_dir / name))
        except error as e:
            print(f"Data invalid: {data_dir / name}: {e}", file=sys.stderr)
            failed = 1
            continue
        print(f"{name:<17} OK  {n} entr{'y' if n == 1 else 'ies'}")
    return failed


def _explain_stored(target: str, state_dir: Path) -> int:
    """A stored job, by veyra_id or posting URL: explained from its `last_eval`, no JD or config needed."""
    from veyra.clock import SystemClock
    from veyra.evaluate.explain import explain_record, render_full
    from veyra.store.jsonl_store import JobStore, find_archived

    store = JobStore.load(state_dir)
    rec = store.get(target) if target.startswith("vy_") else store.find_by_url(target)
    if rec is None and target.startswith("vy_"):
        rec = find_archived(state_dir, target)
    if rec is None:
        print(f"explain: no job {target!r} in {state_dir} (jobs.jsonl or archive)", file=sys.stderr)
        return 2
    if not rec.last_eval:
        print(f"explain: {rec.veyra_id} has no stored evaluation", file=sys.stderr)
        return 2
    print(f"{rec.veyra_id} · {rec.status} · {rec.canonical_url}")
    print(render_full(explain_record(rec, now=SystemClock().now())))
    return 0


def _cmd_explain(args: argparse.Namespace) -> int:
    from veyra.evaluate.explain import explain_breakdown, load_fixture, render_full
    from veyra.evaluate.pipeline import process

    target = Path(args.target)
    if target.suffix.lower() not in {".yaml", ".yml"}:
        return _explain_stored(args.target, args.state_dir)
    if not target.is_file():
        print(f"explain: fixture {args.target!r} not found", file=sys.stderr)
        return 2
    try:
        cfg = load_config(args.config_dir)
    except ConfigError as e:
        print(f"Config invalid ({len(e.errors)} error(s)):", file=sys.stderr)
        for err in e.errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    fx = load_fixture(target)
    breakdown = process(fx.raw, cfg, now=fx.now, first_seen_at=fx.first_seen_at, baseline=fx.baseline)
    print(render_full(explain_breakdown(breakdown, cfg, now=fx.now)))
    return 0


def _load_or_report(config_dir: Path):
    try:
        return load_config(config_dir)
    except ConfigError as e:
        print(f"Config invalid ({len(e.errors)} error(s)):", file=sys.stderr)
        for err in e.errors:
            print(f"  - {err}", file=sys.stderr)
        return None


def _cmd_probe(args: argparse.Namespace) -> int:
    """Hit one source live. --record saves the raw responses as fixtures before any parser exists (§6)."""
    import json

    from veyra.clock import SystemClock
    from veyra.http import HttpClient, HttpError, redact
    from veyra.secrets import load_dotenv
    from veyra.sources.base import SourceError, SourceSkipped
    from veyra.sources.registry import build_adapters

    cfg = _load_or_report(args.config_dir)
    if cfg is None:
        return 1
    load_dotenv()  # API keys (Adzuna) come from the environment or .env
    with HttpClient(cfg.sources.http) as http:
        try:
            adapters = build_adapters(cfg, http, SystemClock(), only=[args.source])
        except ValueError as e:
            print(f"probe: {e}", file=sys.stderr)
            return 2
        for adapter in adapters:
            if args.record:
                out_dir = args.fixtures_dir / adapter.kind
                out_dir.mkdir(parents=True, exist_ok=True)
                if hasattr(adapter, "record"):  # IMAP sources save scrubbed .eml files instead
                    try:
                        saved = adapter.record(out_dir)
                    except (SourceSkipped, SourceError) as e:
                        print(f"{adapter.name}: {type(e).__name__}: {e}")
                        continue
                    print(f"{adapter.name}: {len(saved)} email(s) saved to {out_dir}")
                    for path in saved:
                        print(f"  {path.name}")
                    continue
                try:
                    requests = adapter.probe_requests()
                except SourceSkipped as e:
                    print(f"{adapter.name}: skipped: {e}")
                    continue
                for req in requests:
                    try:
                        resp = http.request(req.method, req.url, params=req.params or None, json=req.json)
                    except HttpError as e:
                        print(f"{adapter.name}: {e}")
                        continue
                    try:
                        body = json.dumps(resp.json(), indent=1, ensure_ascii=False) + "\n"
                        suffix = ".json"
                    except ValueError:
                        body, suffix = resp.text, ".txt"
                    for name, value in (req.params or {}).items():  # never save an API key in a fixture
                        if name in ("app_id", "app_key", "api_key", "key") and str(value):
                            body = body.replace(str(value), "***")
                    path = (
                        out_dir / f"{req.name}.{resp.status_code}{suffix}"
                        if resp.status_code >= 400
                        else (out_dir / f"{req.name}{suffix}")
                    )
                    path.write_text(body, encoding="utf-8")
                    print(
                        f"{adapter.name}: {req.method} {redact(req.url)} → HTTP {resp.status_code}, "
                        f"{len(body):,} chars → {path}"
                    )
                continue
            try:
                postings = list(adapter.list_postings())
            except (SourceError, SourceSkipped, NotImplementedError) as e:
                print(f"{adapter.name}: {type(e).__name__}: {e}")
                continue
            print(f"{adapter.name}: {len(postings)} postings, {adapter.errors} skipped")
            for p in postings[: args.show]:
                when = p.published_at or p.posted_relative_text
                print(f"  - {p.title} | {'; '.join(p.locations_raw)} | {when}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    """fetch → filter → enrich → dedupe/evaluate → select → render → send → mark notified → save (§1, §11).

    --dry-run prints the messages that would be sent and writes nothing. Otherwise Telegram credentials come
    from the environment or a local .env; `notified_at` is set only after the send succeeded, and the state is
    saved either way (a failed send exits 1 so the scheduled workflow shows the failure)."""
    from veyra.clock import SystemClock
    from veyra.digest.telegram import TelegramSender
    from veyra.health import load_health
    from veyra.http import HttpClient
    from veyra.runner import compose, finish, health_table, run_sources, sent_today
    from veyra.secrets import MissingSecret, load_dotenv, telegram_credentials
    from veyra.sources.registry import build_adapters
    from veyra.store.jsonl_store import JobStore, deliver

    cfg = _load_or_report(args.config_dir)
    if cfg is None:
        return 1
    if args.once_per_day and not args.dry_run:
        already = sent_today(args.state_dir, cfg, now=SystemClock().now())
        if already is not None:
            print(f"run: today's digest was already sent at {already:%H:%M} ({cfg.rules.digest.timezone}); "
                  "nothing to do (--once-per-day).")  # fmt: skip
            return 0
    creds = None
    load_dotenv()  # Telegram (real runs) and source API keys (Adzuna, also in dry runs)
    if not args.dry_run:
        try:
            creds = telegram_credentials()
        except MissingSecret as e:
            print(f"run: {e}. Use --dry-run to preview without sending.", file=sys.stderr)
            return 2
    clock, started = SystemClock(), time.perf_counter()
    only = [s for s in (args.sources or "").split(",") if s.strip()] or None
    store = JobStore.load(args.state_dir)
    with HttpClient(cfg.sources.http) as http:
        try:
            adapters = build_adapters(
                cfg, http, clock, only=only, state_dir=args.state_dir, save_budget=not args.dry_run
            )
        except ValueError as e:
            print(f"run: {e}", file=sys.stderr)
            return 2
        report = run_sources(
            adapters,
            store,
            cfg,
            clock=clock,
            previous_health=load_health(args.state_dir),
            baseline=args.baseline,
        )
        now = report.started_at
        out = compose(
            report, store, cfg, now=now, include_rejected=args.csv_include_rejected,
            state_dir=args.state_dir, data_dir=args.data_dir,
        )  # fmt: skip

        if args.dry_run:  # nothing is sent or written
            for i, message in enumerate(out.messages, 1):
                print(f"----- message {i}/{len(out.messages)} ({len(message)} chars) -----")
                print(message)
            if out.csv is not None:
                print(f"----- attachment {out.csv_name}: {out.csv_rows} rows -----")
            for message in out.weekly or ():
                print("----- weekly -----")
                print(message)
            print(f"\nSource health ({time.perf_counter() - started:.0f}s total)")
            print(health_table(report.health, report.notes))
            return 0

        sender = TelegramSender(creds, http)  # type: ignore[arg-type]
        errors: list[Exception] = []

        def send_digest() -> None:
            try:
                sender.send_messages(out.messages)
            except Exception as e:
                errors.append(e)
                raise

        sent = deliver(out.to_mark, send_digest, now=now)
        if sent:
            try:  # extras: a failure here doesn't un-notify the jobs that were already sent
                if out.csv is not None:
                    sender.send_document(out.csv_name, out.csv, caption=f"{out.csv_rows} jobs from this run")
                if out.weekly:
                    sender.send_messages(out.weekly)
            except Exception as e:
                print(f"run: digest sent, but an extra failed: {e}", file=sys.stderr)
    summary = finish(report, store, cfg, args.state_dir, now=now, sent=sent, shown=len(out.to_mark),
                     duration_s=time.perf_counter() - started)  # fmt: skip
    print(health_table(report.health, report.notes))
    if not sent:
        why = errors[0] if errors else "unknown error"
        print(f"run: Telegram send failed ({why}); jobs stay un-notified "
              "and are retried next run. State saved.", file=sys.stderr)  # fmt: skip
        return 1
    print(
        f"Sent {len(out.messages)} message(s); {summary['shown']} jobs marked notified. "
        f"State saved to {args.state_dir}."
    )
    return 0


def _cmd_check_missed(args: argparse.Namespace) -> int:
    """data/missed.yaml recall: which of the jobs you found elsewhere did Veyra see, and why not shown?"""
    from veyra.reports.missed import MissedError, check_missed, load_missed, results_table
    from veyra.store.jsonl_store import JobStore, iter_archived

    cfg = _load_or_report(args.config_dir)
    if cfg is None:
        return 1
    try:
        entries = load_missed(args.data_dir / "missed.yaml")
    except MissedError as e:
        print(f"check-missed: {e}", file=sys.stderr)
        return 1
    records = [*JobStore.load(args.state_dir), *iter_archived(args.state_dir)]
    print(results_table(check_missed(entries, records, cfg)))
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    """`veyra report weekly`: print the Sunday report now (--send also sends it to Telegram)."""
    from veyra.clock import SystemClock
    from veyra.digest.telegram import TelegramError, TelegramSender
    from veyra.http import HttpClient
    from veyra.reports.applications import ApplicationsError
    from veyra.reports.missed import MissedError
    from veyra.runner import weekly_messages
    from veyra.secrets import MissingSecret, load_dotenv, telegram_credentials
    from veyra.store.jsonl_store import JobStore

    cfg = _load_or_report(args.config_dir)
    if cfg is None:
        return 1
    try:
        messages = weekly_messages(
            JobStore.load(args.state_dir), cfg, now=SystemClock().now(), state_dir=args.state_dir,
            data_dir=args.data_dir, strict=True,
        )  # fmt: skip
    except (ApplicationsError, MissedError) as e:
        print(f"report: {e}", file=sys.stderr)
        return 1
    for message in messages:
        print(message)
    if args.send:
        load_dotenv()
        try:
            creds = telegram_credentials()
            with HttpClient(cfg.sources.http) as http:
                TelegramSender(creds, http).send_messages(messages)
        except (MissingSecret, TelegramError) as e:
            print(f"report: {e}", file=sys.stderr)
            return 1
        print("report: sent.")
    return 0


def _cmd_telegram_test(args: argparse.Namespace) -> int:
    """Send one message to check the bot token and chat id (M6 acceptance). With --find-chat, list the chats
    that recently messaged the bot instead (only TELEGRAM_BOT_TOKEN is needed for that)."""
    import os

    from veyra.clock import SystemClock
    from veyra.digest.telegram import TelegramCredentials, TelegramError, TelegramSender
    from veyra.http import HttpClient
    from veyra.secrets import MissingSecret, load_dotenv, telegram_credentials

    cfg = _load_or_report(args.config_dir)
    if cfg is None:
        return 1
    load_dotenv()
    if args.find_chat:
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        if not token:
            print("telegram-test: missing TELEGRAM_BOT_TOKEN (environment or .env)", file=sys.stderr)
            return 2
        with HttpClient(cfg.sources.http) as http:
            try:
                chats = TelegramSender(TelegramCredentials(token, ""), http).recent_chats()
            except TelegramError as e:
                print(f"telegram-test: {e}", file=sys.stderr)
                return 1
        if not chats:
            print("No messages yet: send any message to your bot in Telegram, then run this again.")
            return 1
        for chat_id, name in chats:
            print(f"TELEGRAM_CHAT_ID={chat_id}    ({name})")
        return 0
    try:
        creds = telegram_credentials()
    except MissingSecret as e:
        print(f"telegram-test: {e}", file=sys.stderr)
        return 2
    now = SystemClock().now()
    text = f"<b>Veyra · test message</b> ✓\nThe bot can reach this chat. ({now:%Y-%m-%d %H:%M} UTC)"
    with HttpClient(cfg.sources.http) as http:
        try:
            TelegramSender(creds, http).send_message(text)
        except TelegramError as e:
            print(f"telegram-test: {e}", file=sys.stderr)
            return 1
    print("telegram-test: sent. Check your Telegram chat.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="veyra", description="Find it early. Apply with intent.")
    parser.add_argument("--config-dir", type=Path, default=Path("config"), help="default: ./config")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("validate-config", help="load and validate config/*.yaml and data/*.yaml")
    p.add_argument("--data-dir", type=Path, default=Path("data"), help="applications.yaml, missed.yaml")
    p.set_defaults(func=_cmd_validate_config)
    p = sub.add_parser("explain", help="print the full score breakdown for a job")
    p.add_argument("target", help="fixture.yaml, a veyra_id (vy_…) or a posting URL")
    p.add_argument("--state-dir", type=Path, default=Path(".state/state"), help="default: ./.state/state")
    p.set_defaults(func=_cmd_explain)
    p = sub.add_parser("probe", help="fetch one source live (kind or kind:company); --record saves fixtures")
    p.add_argument("source", help="e.g. greenhouse, greenhouse:pubmatic, jibe:zs")
    p.add_argument("--record", action="store_true", help="save raw responses under --fixtures-dir/<kind>/")
    p.add_argument("--fixtures-dir", type=Path, default=Path("tests/fixtures"))
    p.add_argument("--show", type=int, default=10, help="postings to print (default 10)")
    p.set_defaults(func=_cmd_probe)
    p = sub.add_parser("run", help="run the pipeline: fetch, evaluate, send the digest, save state")
    p.add_argument(
        "--dry-run", action="store_true", help="print the messages to stdout; send and save nothing"
    )
    p.add_argument("--baseline", action="store_true", help="first run: the backlog instead of the digest")
    p.add_argument("--sources", help="comma-separated kinds or names, e.g. greenhouse,lever,jibe:zs")
    p.add_argument("--state-dir", type=Path, default=Path(".state/state"), help="default: ./.state/state")
    p.add_argument("--csv-include-rejected", action="store_true", help="add rejected jobs to the CSV")
    p.add_argument("--data-dir", type=Path, default=Path("data"), help="applications.yaml, missed.yaml")
    p.add_argument(
        "--once-per-day",
        action="store_true",
        help="do nothing if a digest was already sent today (digest timezone); ignored with --dry-run",
    )
    p.set_defaults(func=_cmd_run)
    p = sub.add_parser("telegram-test", help="send one test message (checks TELEGRAM_BOT_TOKEN / _CHAT_ID)")
    p.add_argument("--find-chat", action="store_true", help="print the chat ids that messaged the bot")
    p.set_defaults(func=_cmd_telegram_test)
    p = sub.add_parser(
        "check-missed", help="data/missed.yaml recall: did Veyra see those jobs, and why not shown?"
    )
    p.add_argument("--state-dir", type=Path, default=Path(".state/state"), help="default: ./.state/state")
    p.add_argument("--data-dir", type=Path, default=Path("data"), help="default: ./data")
    p.set_defaults(func=_cmd_check_missed)
    p = sub.add_parser("report", help="print a report now: `veyra report weekly [--send]`")
    p.add_argument("name", choices=["weekly"])
    p.add_argument("--state-dir", type=Path, default=Path(".state/state"), help="default: ./.state/state")
    p.add_argument("--data-dir", type=Path, default=Path("data"), help="default: ./data")
    p.add_argument("--send", action="store_true", help="also send it to Telegram")
    p.set_defaults(func=_cmd_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # e.g. Windows cp1252 consoles cannot encode ✓ △ ₹
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    return args.func(args)
