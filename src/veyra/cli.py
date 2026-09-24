"""Command-line entry point: validate-config (M0), explain (M2/M3), probe + run --dry-run (M4)."""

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
    return 0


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
    from veyra.sources.base import SourceError
    from veyra.sources.registry import build_adapters

    cfg = _load_or_report(args.config_dir)
    if cfg is None:
        return 1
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
                for req in adapter.probe_requests():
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
            except (SourceError, NotImplementedError) as e:
                print(f"{adapter.name}: {type(e).__name__}: {e}")
                continue
            print(f"{adapter.name}: {len(postings)} postings, {adapter.errors} skipped")
            for p in postings[: args.show]:
                when = p.published_at or p.posted_relative_text
                print(f"  - {p.title} | {'; '.join(p.locations_raw)} | {when}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    """Fetch → filter → enrich → dedupe/evaluate → select new. M4 supports --dry-run only: it prints the
    digest to stdout and writes nothing (the Telegram sender and state commits arrive in M6/M7)."""
    from veyra.clock import SystemClock
    from veyra.dedupe import select_new
    from veyra.health import load_health
    from veyra.http import HttpClient
    from veyra.runner import health_table, preview, run_sources
    from veyra.sources.registry import build_adapters
    from veyra.store.jsonl_store import JobStore

    if not args.dry_run:
        print(
            "run: only --dry-run is available until the Telegram sender (M6) and state workflow (M7) exist",
            file=sys.stderr,
        )
        return 2
    cfg = _load_or_report(args.config_dir)
    if cfg is None:
        return 1
    clock, started = SystemClock(), time.perf_counter()
    only = [s for s in (args.sources or "").split(",") if s.strip()] or None
    store = JobStore.load(args.state_dir)  # read-only in a dry run: never saved
    with HttpClient(cfg.sources.http) as http:
        try:
            adapters = build_adapters(cfg, http, clock, only=only)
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
    print(preview(report, select_new(store), store, cfg, now=report.started_at))
    print(f"\nSource health ({time.perf_counter() - started:.0f}s total)")
    print(health_table(report.health, report.notes))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="veyra", description="Find it early. Apply with intent.")
    parser.add_argument("--config-dir", type=Path, default=Path("config"), help="default: ./config")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("validate-config", help="load and validate config/*.yaml")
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
    p = sub.add_parser("run", help="run the pipeline (M4: --dry-run prints the digest, writes nothing)")
    p.add_argument("--dry-run", action="store_true", help="print the digest to stdout; send and save nothing")
    p.add_argument("--baseline", action="store_true", help="first run: the backlog instead of the digest")
    p.add_argument("--sources", help="comma-separated kinds or names, e.g. greenhouse,lever,jibe:zs")
    p.add_argument("--state-dir", type=Path, default=Path(".state/state"), help="default: ./.state/state")
    p.set_defaults(func=_cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # e.g. Windows cp1252 consoles cannot encode ✓ △ ₹
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    return args.func(args)
