"""Command-line entry point. M0 implements `validate-config`; other commands arrive in later milestones."""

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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="veyra", description="Find it early. Apply with intent.")
    parser.add_argument("--config-dir", type=Path, default=Path("config"), help="default: ./config")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("validate-config", help="load and validate config/*.yaml")
    p.set_defaults(func=_cmd_validate_config)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
