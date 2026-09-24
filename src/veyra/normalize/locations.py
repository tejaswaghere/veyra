"""Location strings → Location with tier (HANDOFF §3.1 locations, §7 step 1, §13).

Handles ATS formats like "IND-Pune-EON-Kharadi-Infrastructure", "Pune---Tower 6", "Pune, Maharashtra, India",
"Remote - India", bare "Remote", and Workday's "2 Locations" placeholder (→ unknown, needs detail fetch).
"IN" alone is Indiana, never India; India needs a city/state/country match or the "IND" code.

A trailing 2-letter code ("London, GB", "Chicago, IL") is a US state when it is one, otherwise an ISO country
code. Codes that are both ("DE" Delaware/Germany, "CA", "IL", …) stay US unless the city before the comma is
a known foreign tech hub for that country ("Hamburg, DE"). A bare city with no country or code stays unknown.
"""

from __future__ import annotations

import re
from functools import lru_cache

from veyra.config.models import Locations
from veyra.models import Location
from veyra.normalize.text import fold

_REMOTE = re.compile(r"(?<![\w])(?:remote|work from home|wfh|anywhere|virtual)(?![\w])", re.IGNORECASE)
_WORLDWIDE = re.compile(r"(?<![\w])(?:anywhere|worldwide|global(?:ly)?)(?![\w])", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"^\s*\d+\s+locations?\s*$", re.IGNORECASE)
_INDIA = re.compile(
    r"(?<![\w])(?:india|ind|bharat|maharashtra|karnataka|telangana|tamil nadu|kerala|gujarat|haryana|"
    r"uttar pradesh|west bengal|rajasthan|madhya pradesh|delhi ncr|ncr)(?![\w])",
    re.IGNORECASE,
)
_FOREIGN_COUNTRIES = {
    "united states": "US", "usa": "US", "u.s.": "US", "us": "US", "america": "US",
    "united kingdom": "GB", "uk": "GB", "england": "GB", "scotland": "GB", "ireland": "IE",
    "canada": "CA", "mexico": "MX", "brazil": "BR", "germany": "DE", "france": "FR", "netherlands": "NL",
    "poland": "PL", "spain": "ES", "italy": "IT", "switzerland": "CH", "sweden": "SE", "israel": "IL",
    "singapore": "SG", "malaysia": "MY", "philippines": "PH", "japan": "JP", "china": "CN", "korea": "KR",
    "australia": "AU", "new zealand": "NZ", "uae": "AE", "united arab emirates": "AE", "dubai": "AE",
    "sri lanka": "LK", "bangladesh": "BD", "pakistan": "PK", "costa rica": "CR", "romania": "RO",
    "czech republic": "CZ", "czechia": "CZ", "hungary": "HU", "portugal": "PT", "belgium": "BE",
    "denmark": "DK", "finland": "FI", "norway": "NO", "austria": "AT", "taiwan": "TW", "vietnam": "VN",
    "colombia": "CO", "argentina": "AR", "chile": "CL", "peru": "PE", "turkey": "TR", "egypt": "EG",
    "south africa": "ZA", "nigeria": "NG", "kenya": "KE", "saudi arabia": "SA", "qatar": "QA",
    "indonesia": "ID", "thailand": "TH", "hong kong": "HK", "greece": "GR", "ukraine": "UA",
}  # fmt: skip
# ISO 3166 codes accepted as a ", CC" suffix. "IN" is deliberately absent (Indiana; India needs a city match).
_ISO_CODES = set(_FOREIGN_COUNTRIES.values()) | {
    "US", "LU", "SK", "BG", "RS", "HR", "EE", "LT", "LV", "SI", "IS",
    "MA", "TN", "PA", "MD", "MT", "GE", "AL",
}  # fmt: skip
# Foreign hubs whose country code is also a US state code; consulted only to resolve such a suffix.
_FOREIGN_CITY_FOR_CODE = {
    "DE": {"berlin", "hamburg", "munich", "münchen", "munchen", "frankfurt", "cologne", "köln", "koln",
           "stuttgart", "düsseldorf", "dusseldorf"},
    "CA": {"toronto", "vancouver", "montreal", "montréal", "ottawa", "calgary", "waterloo", "mississauga"},
    "IL": {"tel aviv", "jerusalem", "haifa", "herzliya"},
    "AR": {"buenos aires", "córdoba", "cordoba"},
    "CO": {"bogotá", "bogota", "medellín", "medellin"},
    "PA": {"panama city"},
    "MA": {"casablanca", "rabat"},
    "ID": {"jakarta"},
}  # fmt: skip
_FOREIGN_NAMES = "|".join(re.escape(k) for k in sorted(_FOREIGN_COUNTRIES, key=len, reverse=True))
_FOREIGN_RX = re.compile(rf"(?<![\w])({_FOREIGN_NAMES})(?![\w])", re.IGNORECASE)
_US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY",
    "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND",
    "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC",
}  # fmt: skip
_STATE_SUFFIX = re.compile(r",\s*([A-Z]{2})\b(?:\s*,?\s*(?:\d{5}|USA?|United States))?\s*$")


def _suffix_country(raw: str, text: str) -> str | None:
    """Country from a trailing ", XX" code, or None when there is no usable code."""
    m = _STATE_SUFFIX.search(raw)
    if not m:
        return None
    code = m.group(1)
    if code in _US_STATES:
        city = text.split(",", 1)[0].strip()
        return code if city in _FOREIGN_CITY_FOR_CODE.get(code, ()) else "US"
    return code if code in _ISO_CODES else None


def _tier_patterns(cfg: Locations) -> list[tuple[int, re.Pattern[str]]]:
    return _compile_tiers(tuple((tier, tuple(t.match)) for tier, t in sorted(cfg.tiers.items())))


@lru_cache(maxsize=16)
def _compile_tiers(tiers: tuple[tuple[int, tuple[str, ...]], ...]) -> list[tuple[int, re.Pattern[str]]]:
    return [
        (tier, re.compile(r"(?<![\w])(?:" + "|".join(match) + r")(?![\w])", re.IGNORECASE))
        for tier, match in tiers
    ]


def parse_location(raw: str, cfg: Locations) -> Location:
    text = fold(raw).replace("-", " ").replace("_", " ")
    text = re.sub(r"\s+", " ", text).strip()

    if not text or _PLACEHOLDER.match(text):
        return Location(raw=raw, city=None, country=None, tier=None, remote="no")

    # Best (lowest-numbered) tier whose patterns match.
    tier: int | None = None
    city: str | None = None
    for t, rx in _tier_patterns(cfg):
        m = rx.search(text)
        if m:
            tier = t
            label = cfg.tiers[t].label
            matched = m.group(0)
            city = label if t < max(cfg.tiers) else (None if matched == "india" else matched.title())
            break

    suffix = _suffix_country(raw, text)
    foreign = _FOREIGN_RX.search(text)
    if tier is None and suffix:
        country: str | None = suffix  # "Indianapolis, IN" → US; but "Pune, IN" matched a tier above → India
    elif tier is not None or _INDIA.search(text):
        country = "India"
    elif foreign:
        country = _FOREIGN_COUNTRIES[foreign.group(1).lower()]
    else:
        country = None

    if _REMOTE.search(text):
        if country == "India":
            return Location(
                raw=raw, city=city, country="India", tier=tier or cfg.remote_india_tier, remote="india"
            )
        if country is not None:
            return Location(raw=raw, city=None, country=country, tier=None, remote="global")
        if _WORLDWIDE.search(text):
            return Location(raw=raw, city=None, country=None, tier=cfg.remote_unscoped_tier, remote="global")
        return Location(raw=raw, city=None, country=None, tier=cfg.remote_unscoped_tier, remote="unclear")

    if country == "India" and tier is None:
        tier = max(cfg.tiers)  # India, city not in any tier list → "Other India"
    return Location(raw=raw, city=city, country=country, tier=tier, remote="no")


def parse_locations(
    raws: tuple[str, ...] | list[str], cfg: Locations
) -> tuple[tuple[Location, ...], int | None]:
    """All parsed locations (deduplicated by raw text) and the best tier among them."""
    seen: set[str] = set()
    out: list[Location] = []
    for raw in raws:
        for part in _split_multi(raw):
            if part not in seen:
                seen.add(part)
                out.append(parse_location(part, cfg))
    tiers = [loc.tier for loc in out if loc.tier is not None]
    return tuple(out), (min(tiers) if tiers else None)


def _split_multi(raw: str) -> list[str]:
    """'Pune; Bengaluru' / 'Pune | Mumbai' → separate strings.

    Commas stay: they separate city/state/country within one location.
    """
    return [p.strip() for p in re.split(r"\s*[;|]\s*|\s+/\s+", raw) if p.strip()]


def is_placeholder(raw: str) -> bool:
    """Workday's "2 Locations": a count, not a place."""
    return bool(_PLACEHOLDER.match(raw))


def is_known(loc: Location) -> bool:
    return loc.country is not None or loc.tier is not None or loc.remote != "no"
