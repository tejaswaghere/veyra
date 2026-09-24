"""Command-line entry point. So far: `validate-config` (M0), `explain <fixture|veyra_id|url>` (M2/M3)."""

from __future__ import annotations

import argparse
import sys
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
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # e.g. Windows cp1252 consoles cannot encode ✓ △ ₹
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    return args.func(args)
