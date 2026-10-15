"""Broad filter (HANDOFF §6): a cheap check before enrich. Everything dropped is only counted.

Keep a posting when (any location is India / India-remote / unscoped-remote, **or** its location is
unknown) **and** its title matches any role tier (ambiguous included).
"""

from __future__ import annotations

from veyra.config import VeyraConfig
from veyra.models import RawPosting, RoleTier
from veyra.normalize.locations import parse_locations
from veyra.normalize.titles import clean_title, role_tier


def location_ok(raw: RawPosting, cfg: VeyraConfig) -> bool:
    """False only when every location is known and outside India (same rule as the gate's OUTSIDE_INDIA)."""
    locations, _ = parse_locations(raw.locations_raw, cfg.profile.locations)
    return not locations or any(loc.country in (None, "India") for loc in locations)


def title_ok(raw: RawPosting, cfg: VeyraConfig) -> bool:
    tier, _ = role_tier(clean_title(raw.title, cfg.rules.gates), cfg.profile.roles, raw.title)
    return tier != RoleTier.NONE


def passes(raw: RawPosting, cfg: VeyraConfig) -> bool:
    return location_ok(raw, cfg) and title_ok(raw, cfg)
