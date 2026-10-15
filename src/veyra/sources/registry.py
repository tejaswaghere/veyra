"""Build adapters from sources.yaml (HANDOFF §3.3): one per enabled company whose source kind is enabled,
plus the company-independent sources (Adzuna)."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from veyra.clock import Clock
from veyra.config import VeyraConfig
from veyra.http import HttpClient
from veyra.sources.adzuna import AdzunaAdapter
from veyra.sources.ashby import AshbyAdapter
from veyra.sources.base import SourceAdapter
from veyra.sources.budget import CallBudget
from veyra.sources.email_alerts.linkedin import LinkedInEmailAdapter
from veyra.sources.greenhouse import GreenhouseAdapter
from veyra.sources.jibe import JibeAdapter
from veyra.sources.lever import LeverAdapter
from veyra.sources.workday import WorkdayAdapter

ADAPTERS: dict[str, type[SourceAdapter]] = {
    a.kind: a for a in (GreenhouseAdapter, LeverAdapter, AshbyAdapter, JibeAdapter, WorkdayAdapter)
}  # per-company sources
STANDALONE = ("adzuna", "email")


def build_adapters(
    cfg: VeyraConfig,
    http: HttpClient,
    clock: Clock,
    *,
    only: Iterable[str] | None = None,
    state_dir: Path | str | None = None,
    save_budget: bool = False,
) -> list[SourceAdapter]:
    """`only` filters by kind ("greenhouse") or full name ("greenhouse:pubmatic"). Unknown filters raise.

    Adzuna's call budget is read from `state_dir` and, only with `save_budget` (a real run), written back."""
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

    email = toggles.email_alerts
    email_named = bool(wanted & {"email", "email:linkedin"})  # explicit request works even while disabled
    if (email.enabled and email.parsers["linkedin"].enabled and not wanted) or email_named:
        adapters.append(LinkedInEmailAdapter(email, None, http, clock))

    if toggles.adzuna.enabled and (not wanted or "adzuna" in wanted):
        budget = CallBudget.load(
            toggles.adzuna.budget, state_dir if save_budget else None, read_from=state_dir
        )
        adapters.append(AdzunaAdapter(toggles.adzuna, None, http, clock, budget=budget))

    if wanted:
        known = {a.kind for a in adapters} | {a.name for a in adapters}
        unknown = sorted(wanted - known)
        if unknown:
            raise ValueError(
                f"unknown or unavailable source(s): {', '.join(unknown)} "
                f"(implemented: {', '.join(sorted([*ADAPTERS, *STANDALONE]))})"
            )
    return adapters
