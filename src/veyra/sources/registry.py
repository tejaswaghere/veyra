"""Build adapters from sources.yaml (HANDOFF §3.3): one per enabled company whose source kind is enabled."""

from __future__ import annotations

from collections.abc import Iterable

from veyra.clock import Clock
from veyra.config import VeyraConfig
from veyra.http import HttpClient
from veyra.sources.base import SourceAdapter
from veyra.sources.greenhouse import GreenhouseAdapter
from veyra.sources.jibe import JibeAdapter
from veyra.sources.lever import LeverAdapter
from veyra.sources.workday import WorkdayAdapter

ADAPTERS: dict[str, type[SourceAdapter]] = {
    a.kind: a for a in (GreenhouseAdapter, LeverAdapter, JibeAdapter, WorkdayAdapter)
}  # adzuna (M8), email (M9) join here


def build_adapters(
    cfg: VeyraConfig, http: HttpClient, clock: Clock, *, only: Iterable[str] | None = None
) -> list[SourceAdapter]:
    """`only` filters by kind ("greenhouse") or full name ("greenhouse:pubmatic"). Unknown filters raise."""
    wanted = {s.strip() for s in only or () if s.strip()}
    toggles = cfg.sources.sources
    adapters: list[SourceAdapter] = []
    for company in cfg.sources.companies:
        kind = company.source.type
        cls = ADAPTERS.get(kind)
        kind_cfg = getattr(toggles, kind, None)
        if not company.enabled or cls is None or kind_cfg is None or not kind_cfg.enabled:
            continue
        name = f"{kind}:{company.id}"
        if wanted and kind not in wanted and name not in wanted:
            continue
        extra = {"locations": cfg.profile.locations} if kind == "workday" else {}  # India facet detection
        adapters.append(cls(kind_cfg, company, http, clock, **extra))
    if wanted:
        known = {a.kind for a in adapters} | {a.name for a in adapters}
        unknown = sorted(wanted - known)
        if unknown:
            raise ValueError(
                f"unknown or unavailable source(s): {', '.join(unknown)} "
                f"(implemented kinds: {', '.join(sorted(ADAPTERS))})"
            )
    return adapters
