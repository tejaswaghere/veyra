"""Source adapter interface (HANDOFF §5).

Adapters are the only code besides the store and Telegram that does I/O. They map a source's payload to
`RawPosting`s and interpret nothing beyond field mapping.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, ClassVar

from pydantic import BaseModel

from veyra.clock import Clock
from veyra.config.models import Company
from veyra.http import HttpClient, HttpError
from veyra.models import Completeness, RawPosting


class SourceError(Exception):
    """Expected, reportable failure (HTTP 4xx/5xx, unparseable payload)."""


class SourceSkipped(Exception):
    """The source deliberately did not run (missing credentials, budget used up). Health status `skipped`."""


@dataclass(frozen=True)
class ProbeRequest:
    """One request `veyra probe --record` sends and saves verbatim, e.g. the first list page."""

    name: str  # fixture file stem, e.g. "pubmatic_jobs"
    method: str
    url: str
    params: dict[str, Any] = field(default_factory=dict)
    json: Any = None


class SourceAdapter(ABC):
    kind: ClassVar[str]  # "workday", "greenhouse", …
    completeness: ClassVar[Completeness]
    enrich_budget: ClassVar[int | None] = None  # max enrich() calls per run; None = no detail fetch needed

    def __init__(self, cfg: BaseModel, company: Company | None, http: HttpClient, clock: Clock):
        self.cfg, self.company, self.http, self.clock = cfg, company, http, clock
        self.errors = 0  # skipped malformed items + failed enrich calls → health status "partial"
        self.notes: list[str] = []  # short, secret-free explanations for the health record
        self.zero_yield_suspect = False  # input arrived but nothing parsed (email alerts) → `warn_zero`

    @property
    def name(self) -> str:
        return f"{self.kind}:{self.company.id}" if self.company else self.kind

    @abstractmethod
    def probe_requests(self) -> list[ProbeRequest]:
        """The raw requests to record as fixtures before a parser exists (§6, §15 rule 3)."""

    @abstractmethod
    def list_postings(self) -> Iterator[RawPosting]:
        """Yield list-level postings. Raise SourceError on failure. Never swallow errors to return []."""

    def enrich(self, p: RawPosting) -> RawPosting:
        """Optional detail fetch (description, exact date, all locations). Called only for broad-filter
        survivors, up to `enrich_budget`. Per-item failures → return p unchanged and count an error."""
        return p

    # helpers

    def fetch_json(self, url: str, *, params: dict[str, Any] | None = None, body: Any = None) -> Any:
        try:
            if body is None:
                return self.http.get_json(url, params=params)
            return self.http.post_json(url, body, params=params)
        except HttpError as e:
            raise SourceError(str(e)) from None

    def skip(self, item_ref: str, error: Exception) -> None:
        """Record a malformed item that was skipped (not fatal)."""
        self.errors += 1
        if len(self.notes) < 3:
            self.notes.append(f"skipped {item_ref}: {type(error).__name__}: {error}"[:200])
