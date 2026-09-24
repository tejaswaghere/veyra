"""Generate the `companies:` block of config/sources.yaml from docs/companies_validated.csv (§3.3, M0).

    python tools/csv_to_companies.py                          # print the block to stdout
    python tools/csv_to_companies.py --write config/sources.yaml   # replace `companies:` to end of file

After the first generation the block is hand-maintained; re-running --write overwrites hand edits.

Derivation rules:
- source: only rows whose adapter_phase is V1 (not V1.5) get an adapter, parsed from ats_identifier;
  everything else is `type: none` (watchlist-only, recognised in Adzuna/email results).
- mode: `search` for the companies §3.3 names, `full` for the rest.
- boost: P1 → 1, otherwise 0; +1 for employers with a large India engineering centre and internal
  mobility (PHASE0_REPORT §E). Capped at 3. These are defaults to tune by hand.
- enabled: true, except Workday entries whose site is still TBD (none left: Cohesity confirmed in M5).
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CSV = REPO / "docs" / "companies_validated.csv"

ID_OVERRIDES = {"Red Hat": "redhat", "BMC Software / BMC Helix": "bmc"}
EXTRA_ALIASES = {
    "redhat": ["red hat india"],
    "citi": ["citibank", "citigroup", "citicorp services india"],
    "cybage": ["cybage software"],
    "deutsche-bank": ["deutsche india"],
    "zs": ["zs associates"],
    "bny": ["bny mellon", "bank of new york mellon"],
    "fis": ["fis global", "fidelity national information services"],
    "dassault-systemes": ["dassault systemes", "dassault"],
    "tcs": ["tata consultancy services"],
    "persistent-systems": ["persistent"],
    "sap": ["sap labs"],
}
CATEGORY_MAP = {
    "Product / Technology": "product",
    "Product / AI SaaS": "product",
    "Product / AI": "product",
    "Cybersecurity Product": "product",
    "Healthtech Product": "product",
    "Product Engineering / Services": "product_engineering",
    "Product Engineering": "product_engineering",
    "Analytics / AI consulting": "analytics_consulting",
    "Fintech / GCC": "fintech_gcc",
    "Fintech / SaaS": "fintech",
    "Fintech / Technology": "fintech",
    "BFSI / GCC": "bfsi_gcc",
    "GCC / Industrial Technology": "gcc_industrial",
    "GCC": "gcc",
    "Technology / Consulting": "consulting",
    "IT Services / Consulting": "it_services",
}
SEARCH_MODE = {"citi", "barclays", "deutsche-bank", "accenture", "salesforce", "adobe", "fiserv"}
SEARCH_TEXTS = ["machine learning", "data scientist", "python", "software engineer", "analyst"]
MOBILITY_BOOST = {"mastercard", "barclays", "deutsche-bank", "citi", "nvidia", "crowdstrike", "vois"}
PRIORITY_BOOST = {"P1": 1, "P2": 0, "P3": 0}

_V1_PHASE = re.compile(r"^V1(?![.\d])")
_KV = re.compile(r"(\w+)=(\S+)")
_BARE = re.compile(r"^[A-Za-z_][A-Za-z0-9_. /-]*$")
_YAML_WORDS = {"yes", "no", "true", "false", "null", "on", "off", "y", "n", "~"}


def slugify(name: str) -> str:
    if name in ID_OVERRIDES:
        return ID_OVERRIDES[name]
    base = re.sub(r"\(.*?\)", "", name)
    base = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")


def aliases_for(name: str, company_id: str) -> list[str]:
    """Lowercased name without parentheticals (or its ' / ' parts), no-space form, parenthetical, extras.

    The CSV's seed_name is deliberately not used: where it differs it is either covered by the
    ' / ' split (BMC Software) or ambiguous (Veritas → both Cohesity and Arctera).
    """

    def norm(s: str) -> str:
        return re.sub(r"\s+", " ", s).strip().lower()

    main = norm(re.sub(r"\(.*?\)", "", name))
    if " / " in main:  # "BMC Software / BMC Helix" → each part is its own alias
        candidates = [norm(x) for x in main.split(" / ")]
    else:
        candidates = [main, main.replace(" ", "")]
    candidates += [norm(x) for x in re.findall(r"\((.*?)\)", name)]
    candidates += EXTRA_ALIASES.get(company_id, [])
    out: list[str] = []
    for c in candidates:
        if c and c not in out:
            out.append(c)
    return out


def category_for(raw: str) -> str:
    key = re.sub(r"\s*\(.*?\)\s*", "", raw).strip()
    if key not in CATEGORY_MAP:
        raise ValueError(f"unmapped category {raw!r}; add it to CATEGORY_MAP")
    return CATEGORY_MAP[key]


def source_for(company_id: str, adapter_phase: str, ats_identifier: str) -> dict[str, object]:
    if not _V1_PHASE.match(adapter_phase.strip()):
        return {"type": "none"}
    kind, _, rest = ats_identifier.partition(":")
    kind = kind.strip()
    params = dict(_KV.findall(rest))
    if kind == "workday":
        src: dict[str, object] = {"type": "workday", **{k: params[k] for k in ("host", "tenant", "site")}}
        if company_id in SEARCH_MODE:
            src["mode"] = "search"
            src["search_texts"] = list(SEARCH_TEXTS)
        else:
            src["mode"] = "full"
        return src
    if kind == "greenhouse":
        return {"type": "greenhouse", "board": params["board"]}
    if kind == "lever":
        return {"type": "lever", "site": params["site"]}
    if kind == "jibe":
        return {"type": "jibe", "base": params["base"]}
    raise ValueError(f"{company_id}: adapter_phase {adapter_phase!r} but unsupported ATS {ats_identifier!r}")


def build_companies(csv_path: Path = DEFAULT_CSV) -> list[dict[str, object]]:
    with csv_path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    companies = []
    for row in rows:
        cid = slugify(row["company"])
        source = source_for(cid, row["adapter_phase"], row["ats_identifier"])
        boost = PRIORITY_BOOST.get(row["veyra_priority"].strip(), 0) + (1 if cid in MOBILITY_BOOST else 0)
        companies.append(
            {
                "id": cid,
                "name": row["company"].strip(),
                "aliases": aliases_for(row["company"], cid),
                "category": category_for(row["category"]),
                "boost": min(boost, 3),
                "enabled": source.get("site") != "TBD",
                "source": source,
                "_comment": f"{row['veyra_priority']} · {row['decision']} · {row['adapter_phase']}",
            }
        )
    return companies


def _scalar(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    s = str(value)
    if _BARE.match(s) and s.lower() not in _YAML_WORDS:
        return s
    return json.dumps(s, ensure_ascii=False)


def _flow(value: object) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(_flow(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {_flow(v)}" for k, v in value.items()) + "}"
    return _scalar(value)


def render(companies: list[dict[str, object]]) -> str:
    lines = [
        "companies:            # generated in M0 from docs/companies_validated.csv, then hand-maintained"
    ]
    for c in companies:
        lines.append(f"  # {c['_comment']}")
        lines.append(f"  - id: {c['id']}")
        for key in ("name", "aliases", "category", "boost", "enabled", "source"):
            lines.append(f"    {key}: {_flow(c[key])}")
    return "\n".join(lines) + "\n"


def write_into(sources_yaml: Path, block: str) -> None:
    text = sources_yaml.read_text(encoding="utf-8")
    match = re.search(r"^companies:", text, flags=re.MULTILINE)
    head = text[: match.start()] if match else text.rstrip("\n") + "\n\n"
    sources_yaml.write_text(head + block, encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--write", type=Path, help="sources.yaml to update in place")
    args = parser.parse_args(argv)
    block = render(build_companies(args.csv))
    if args.write:
        write_into(args.write, block)
        print(f"wrote {block.count('- id:')} companies to {args.write}", file=sys.stderr)
    else:
        sys.stdout.write(block)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
