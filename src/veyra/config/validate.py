"""Cross-file config checks that a single pydantic model cannot express (HANDOFF §3.4)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from veyra.config.loader import VeyraConfig


def cross_file_errors(cfg: VeyraConfig) -> list[str]:
    errors: list[str] = []
    company_ids = {c.id for c in cfg.sources.companies}
    if company_ids:
        unknown = sorted(set(cfg.rules.gates.level_ladders.bank.companies) - company_ids)
        if unknown:
            errors.append(
                "rules.yaml: gates.level_ladders.bank.companies: unknown company ids "
                f"(not in sources.yaml companies): {', '.join(unknown)}"
            )
    return errors


def summarize(cfg: VeyraConfig) -> list[str]:
    """Human-readable one-liners for `veyra validate-config`."""
    companies = cfg.sources.companies
    by_type: dict[str, int] = {}
    for c in companies:
        if c.enabled:
            by_type[c.source.type] = by_type.get(c.source.type, 0) + 1
    adapters = ", ".join(f"{t} {n}" for t, n in sorted(by_type.items()) if t != "none")
    return [
        f"profile.yaml  OK  batch {cfg.profile.candidate.batch_year}, "
        f"{len(cfg.profile.locations.tiers)} location tiers",
        f"rules.yaml    OK  bands {cfg.rules.bands.strong}/{cfg.rules.bands.good}/{cfg.rules.bands.review}, "
        f"ordering {cfg.rules.ordering}",
        f"sources.yaml  OK  {len(companies)} companies ({adapters}; watchlist-only {by_type.get('none', 0)})",
    ]
