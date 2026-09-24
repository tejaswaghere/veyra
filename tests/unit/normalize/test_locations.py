"""Location parsing (HANDOFF §13: the listed ATS strings, Indiana trap, placeholders, remote variants)."""

from __future__ import annotations

import pytest

from veyra.config import VeyraConfig
from veyra.normalize.locations import is_known, parse_location, parse_locations


@pytest.mark.parametrize(
    ("raw", "city", "country", "tier", "remote"),
    [
        # §13 list
        ("IND-Pune-EON-Kharadi-Infrastructure", "Pune", "India", 1, "no"),
        ("India - Pune", "Pune", "India", 1, "no"),
        ("Pune---Tower 6", "Pune", "India", 1, "no"),
        ("Pune, Maharashtra, India", "Pune", "India", 1, "no"),
        ("Hinjewadi", "Pune", "India", 1, "no"),
        ("Indianapolis, IN", None, "US", None, "no"),  # IN = Indiana, never India
        ("2 Locations", None, None, None, "no"),  # Workday placeholder → unknown until detail fetch
        ("Remote - India", None, "India", 4, "india"),
        ("Remote", None, None, 4, "unclear"),
        # more variants
        ("IND-Pune-Panchshil", "Pune", "India", 1, "no"),
        ("Pune - Tower 6", "Pune", "India", 1, "no"),
        ("Pune, IN", "Pune", "India", 1, "no"),  # India city match wins over the 'IN' suffix
        ("Navi Mumbai, Maharashtra", "Mumbai", "India", 2, "no"),
        ("Thane", "Mumbai", "India", 2, "no"),
        ("Bengaluru, Karnataka, India", "Bangalore", "India", 3, "no"),
        ("IND-Bangalore-Whitefield", "Bangalore", "India", 3, "no"),
        ("Hyderabad, Telangana", "Hyderabad", "India", 4, "no"),
        ("Gurugram", "Gurugram", "India", 4, "no"),
        ("India", None, "India", 4, "no"),
        ("Mysuru, Karnataka", None, "India", 4, "no"),  # India, city not in any tier → Other India
        ("Remote, Pune", "Pune", "India", 1, "india"),
        ("Remote - United States", None, "US", None, "global"),
        ("Remote (Anywhere)", None, None, 4, "global"),
        ("Singapore", None, "SG", None, "no"),
        ("London, United Kingdom", None, "GB", None, "no"),
        ("Austin, TX", None, "US", None, "no"),
        ("Sydney", None, None, None, "no"),  # unknown, not assumed foreign
        # ISO country-code suffixes (Greenhouse "City, CC"), seen in live PubMatic/Druva payloads
        ("London, GB", None, "GB", None, "no"),
        ("Stockholm, SE", None, "SE", None, "no"),
        ("Paris, FR", None, "FR", None, "no"),
        ("Mexico City, MX", None, "MX", None, "no"),
        ("New York, US", None, "US", None, "no"),
        ("Bogotá, Colombia", None, "CO", None, "no"),
        # codes that are both a US state and a country: US unless the city is a known foreign hub
        ("Hamburg, DE", None, "DE", None, "no"),
        ("Wilmington, DE", None, "US", None, "no"),
        ("Toronto, CA", None, "CA", None, "no"),
        ("Santa Clara, CA", None, "US", None, "no"),
        ("Tel Aviv, IL", None, "IL", None, "no"),
        ("Chicago, IL", None, "US", None, "no"),
        ("Hamburg", None, None, None, "no"),  # no code: a bare city stays unknown, like Sydney
    ],
)
def test_parse_location(raw: str, city, country, tier, remote, cfg: VeyraConfig) -> None:
    loc = parse_location(raw, cfg.profile.locations)
    assert (loc.city, loc.country, loc.tier, loc.remote) == (city, country, tier, remote)
    assert loc.raw == raw


def test_parse_locations_best_tier_and_split(cfg: VeyraConfig) -> None:
    locs, best = parse_locations(("Bengaluru, India; Pune, India", "Hyderabad"), cfg.profile.locations)
    assert [loc.tier for loc in locs] == [3, 1, 4]
    assert best == 1


def test_parse_locations_unknown(cfg: VeyraConfig) -> None:
    locs, best = parse_locations(("2 Locations",), cfg.profile.locations)
    assert best is None
    assert not is_known(locs[0])
    locs, best = parse_locations((), cfg.profile.locations)
    assert (locs, best) == ((), None)


def test_duplicate_raw_strings_are_collapsed(cfg: VeyraConfig) -> None:
    locs, _ = parse_locations(("Pune", "Pune"), cfg.profile.locations)
    assert len(locs) == 1
