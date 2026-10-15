"""Find startups with a public Ashby / Greenhouse / Lever board that has India jobs, and print
ready-to-paste `companies:` entries for config/sources.yaml.

    python tools/discover_startups.py                    # YC companies hiring in India + SEED below
    python tools/discover_startups.py --no-yc            # SEED only
    python tools/discover_startups.py --name "Sarvam AI" --name Krutrim   # just these

Candidates: YC companies whose yc-oss record says isHiring and lists an India location
(https://yc-oss.github.io/api/companies/hiring.json, an unofficial daily mirror of YC's directory), plus
the hand-kept SEED list of Indian startups. Wellfound is not probed: its terms forbid automated access.

For each candidate a few board slugs are guessed from its name and website domain and each ATS API is
asked once (≥1 s apart per host, like the daily run). A board is reported when it has ≥1 job whose
location looks Indian. Companies already in sources.yaml (by id or alias) are skipped.

The output is a starting point: review each entry (aliases, boost) before pasting it in.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any

import httpx
import yaml

REPO = Path(__file__).resolve().parents[1]
YC_HIRING = "https://yc-oss.github.io/api/companies/hiring.json"
USER_AGENT = "Veyra/0.1 (personal job alerts; startup board discovery)"

# Indian startups worth checking whatever YC says. name → website (used for slug guesses).
SEED: dict[str, str] = {
    "Sarvam AI": "sarvam.ai", "Krutrim": "olakrutrim.com", "CRED": "cred.club", "Zepto": "zeptonow.com",
    "Groww": "groww.in", "Meesho": "meesho.com", "Razorpay": "razorpay.com", "PhonePe": "phonepe.com",
    "Postman": "postman.com", "BrowserStack": "browserstack.com", "Atlan": "atlan.com",
    "Hasura": "hasura.io", "Juspay": "juspay.in", "Setu": "setu.co", "Plivo": "plivo.com",
    "Exotel": "exotel.com", "Haptik": "haptik.ai", "Uniphore": "uniphore.com",
    "Observe.AI": "observe.ai", "InMobi": "inmobi.com", "Glance": "glance.com",
    "ShareChat": "sharechat.com", "Dream11": "dream11.com", "upGrad": "upgrad.com", "Zeta": "zeta.tech",
    "slice": "sliceit.com", "Jupiter": "jupiter.money", "smallcase": "smallcase.com",
    "Chargebee": "chargebee.com", "Whatfix": "whatfix.com", "Innovaccer": "innovaccer.com",
    "Icertis": "icertis.com", "Helpshift": "helpshift.com", "Vymo": "getvymo.com",
    "Sprinto": "sprinto.com", "Rocketlane": "rocketlane.com", "Hevo Data": "hevodata.com",
    "Signzy": "signzy.com", "Yellow.ai": "yellow.ai", "Gupshup": "gupshup.io",
    "LeadSquared": "leadsquared.com", "Freshworks": "freshworks.com", "Clevertap": "clevertap.com",
    "MoEngage": "moengage.com", "Fractal": "fractal.ai", "Tracxn": "tracxn.com",
    "Unacademy": "unacademy.com", "Spinny": "spinny.com", "CARS24": "cars24.com",
    "Urban Company": "urbancompany.com", "Lenskart": "lenskart.com", "Ather Energy": "atherenergy.com",
    "Pocket FM": "pocketfm.com", "Composio": "composio.dev", "Simplismart": "simplismart.ai",
    "Neysa": "neysa.ai", "Giga ML": "gigaml.com", "Rapido": "rapido.bike",
    "Ultrahuman": "ultrahuman.com", "Scaler": "scaler.com", "Infra.Market": "infra.market",
}  # fmt: skip

ATS = {
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{slug}",
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
    "lever": "https://api.lever.co/v0/postings/{slug}?mode=json",
}
INDIA = re.compile(
    r"\b(india|bengaluru|bangalore|pune|mumbai|hyderabad|chennai|gurugram|gurgaon|noida|delhi|kolkata|"
    r"ahmedabad|jaipur|kochi|indore|coimbatore|chandigarh|thane)\b",
    re.IGNORECASE,
)
_last_hit: dict[str, float] = {}


def slugify(text: str, sep: str = "") -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", sep, text).strip(sep)


def slug_guesses(name: str, website: str | None) -> list[str]:
    base = re.sub(r"\b(inc|pvt|ltd|private|limited|technologies|labs|ai)\b\.?", " ", name, flags=re.I)
    out = [slugify(name), slugify(name, "-"), slugify(base), slugify(base, "-")]
    if website:
        host = re.sub(r"^https?://(www\.)?", "", website.strip().lower()).split("/")[0]
        out.append(slugify(host.split(".")[0]))
    return [s for s in dict.fromkeys(out) if s]


def get_json(client: httpx.Client, url: str) -> Any:
    host = httpx.URL(url).host
    wait = 1.0 - (time.monotonic() - _last_hit.get(host, 0.0))
    if wait > 0:
        time.sleep(wait)
    _last_hit[host] = time.monotonic()
    try:
        r = client.get(url)
    except httpx.HTTPError:
        return None
    return r.json() if r.status_code == 200 and "json" in r.headers.get("content-type", "") else None


def india_jobs(kind: str, payload: Any) -> tuple[int, int]:
    """(jobs with an Indian location, all jobs)."""
    if kind == "lever":
        jobs = payload if isinstance(payload, list) else []
        cats = [j.get("categories") or {} for j in jobs]
        locs = [
            f"{j.get('country')} {c.get('location')} {c.get('allLocations')}"
            for j, c in zip(jobs, cats, strict=True)
        ]
    else:
        jobs = payload.get("jobs") or [] if isinstance(payload, dict) else []
        if kind == "ashby":
            locs = [f"{j.get('location')} {j.get('address')} {j.get('secondaryLocations')}" for j in jobs]
        else:
            locs = [f"{(j.get('location') or {}).get('name')} {j.get('offices')}" for j in jobs]
    india = sum(1 for loc in locs if INDIA.search(loc) or re.search(r"'IN'|\bIN\b", loc))
    return india, len(jobs)


def probe(client: httpx.Client, name: str, website: str | None) -> tuple[str, str, int, int] | None:
    for slug in slug_guesses(name, website):
        for kind, url in ATS.items():
            payload = get_json(client, url.format(slug=slug))
            if payload is None:
                continue
            india, total = india_jobs(kind, payload)
            if total:
                return kind, slug, india, total
    return None


def yc_india(client: httpx.Client) -> dict[str, str]:
    r = client.get(YC_HIRING, timeout=90)
    r.raise_for_status()
    return {
        c["name"]: c.get("website") or ""
        for c in r.json()
        if re.search(r"\bIndia\b", c.get("all_locations") or "") and c.get("status") in (None, "Active")
    }


def known_companies() -> set[str]:
    data = yaml.safe_load((REPO / "config" / "sources.yaml").read_text(encoding="utf-8"))
    known: set[str] = set()
    for c in data.get("companies") or []:
        known |= {slugify(c["id"]), slugify(c["name"]), *(slugify(a) for a in c.get("aliases") or [])}
    return known


def entry(name: str, kind: str, slug: str, india: int, total: int, origin: str) -> str:
    key = {"ashby": "org", "greenhouse": "board", "lever": "site"}[kind]
    cid = slugify(name, "-")
    return (
        f"  # startup · {origin} · {india}/{total} jobs in India at discovery\n"
        f"  - id: {cid}\n"
        f"    name: {yaml.safe_dump(name, default_style=None).strip().removesuffix('...').strip()}\n"
        f"    aliases: [{name.lower()}]\n"
        f"    category: startup\n"
        f"    boost: 0\n"
        f"    enabled: true\n"
        f"    source: {{type: {kind}, {key}: {slug}}}\n"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--no-yc", action="store_true", help="skip the YC hiring list")
    ap.add_argument("--name", action="append", help="probe only these names (repeatable)")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]  # '·' on a Windows console

    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=20, follow_redirects=True) as client:
        if args.name:
            candidates = {n: SEED.get(n, "") for n in args.name}
            origins = dict.fromkeys(args.name, "manual")
        else:
            candidates, origins = dict(SEED), dict.fromkeys(SEED, "seed")
            if not args.no_yc:
                for n, w in yc_india(client).items():
                    candidates.setdefault(n, w)
                    origins.setdefault(n, "YC")
        known = known_companies()
        found, none_india, missing = [], [], []
        for i, (name, website) in enumerate(sorted(candidates.items()), 1):
            if slugify(name) in known:
                continue
            print(f"[{i}/{len(candidates)}] {name}", file=sys.stderr)
            hit = probe(client, name, website)
            if hit is None:
                missing.append(name)
            elif hit[2] == 0:
                none_india.append(f"{name} ({hit[0]}:{hit[1]}, {hit[3]} jobs, none in India)")
            else:
                found.append(entry(name, *hit, origins[name]))

    print("# --- paste under `companies:` in config/sources.yaml (review first) ---")
    print("".join(found), end="")
    print(f"\n# boards with no India jobs today: {'; '.join(none_india) or '-'}")
    print(f"# no public Ashby/Greenhouse/Lever board found: {', '.join(missing) or '-'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
