"""Preview rotation offline. --collect reads only the listed public employer feeds into ignored storage."""

import argparse
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter

from veyra.clock import SystemClock
from veyra.config import load_config
from veyra.http import HttpClient
from veyra.models import RawPosting
from veyra.pilot import Discovery, Pilot
from veyra.sources.base import SourceError, failure_code
from veyra.sources.registry import build_adapters


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--all-boards", action="store_true", help="combine pilot and configured public boards")
    group.add_argument(
        "--existing", action="store_true", help="use the existing Greenhouse, Lever and Ashby boards instead"
    )
    group.add_argument("--discovery", action="store_true", help="use isolated exploratory boards")
    args = parser.parse_args()
    clock = SystemClock()
    now = clock.now()
    pilot = Pilot.load()
    cfg = pilot.configure(load_config("config"), now.astimezone(ZoneInfo("Asia/Kolkata")).date())
    names = pilot.boards()
    if args.existing or args.all_boards:
        names = (names if args.all_boards else []) + [
            f"{c.source.type}:{c.id}"
            for c in load_config("config").sources.companies
            if c.enabled and c.source.type in {"greenhouse", "lever", "ashby"}
        ]
    if args.discovery:
        extra = Discovery.load()
        cfg = extra.configure(cfg)
        names = extra.boards()
    if not names:
        parser.error("No enabled pilot boards")
    print("Boards", *names)
    print(
        "Adzuna preview", cfg.sources.sources.adzuna.what, "verification reserve", pilot.verification_reserve
    )
    print("Workday preview", cfg.sources.sources.workday.early_career_search_texts)
    if not args.collect:
        return
    folder = Path(".private/discovery" if args.discovery else ".private/pilot")
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{now:%Y%m%dT%H%M%SZ}.jsonl"
    codec = TypeAdapter(RawPosting)
    failures = 0
    results = {}
    with HttpClient(cfg.sources.http.model_copy(update={"max_retries": 0})) as http, dest.open("xb") as out:
        for adapter in build_adapters(cfg, http, clock, only=names):
            count = texts = 0
            try:
                for raw in adapter.list_postings():
                    out.write(codec.dump_json(raw) + b"\n")
                    count += 1
                    texts += bool(raw.description_text)
                print(
                    adapter.name, count, "listed", texts, "with text", adapter.errors, "skipped", flush=True
                )
                results[adapter.name] = dict(listed=count, texts=texts, skipped=adapter.errors)
                failures += bool(adapter.errors)
            except SourceError as e:
                failures += 1
                code = failure_code(e)
                results[adapter.name] = dict(listed=count, texts=texts, error=code)
                print(adapter.name, code)
                if code in {"HTTP 401", "HTTP 403", "HTTP 429"}:
                    break
    complete = not failures and set(names) == set(results)
    health = dict(start=now.isoformat(), end=clock.now().isoformat(), boards=results, complete=complete)
    with dest.with_suffix(".health.json").open("x", encoding="utf8") as f:
        json.dump(health, f, indent=2)
    if not complete:
        raise SystemExit("Partial snapshot. Do not infer closures.")


if __name__ == "__main__":
    main()
