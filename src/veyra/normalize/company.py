"""Company-name → company_id via configured aliases (HANDOFF §3.3 companies, §10 layer 4)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from veyra.config.models import Company

# Legal/entity suffixes dropped before alias lookup: "Red Hat India Pvt. Ltd." → "red hat india" → "red hat".
# Applied after normalize_company_name, so "N.A." has already become "n a".
_LEGAL = re.compile(
    r"(?<![\w])(?:pvt|private|ltd|limited|llp|llc|inc|incorporated|corp|corporation|co|company|plc|gmbh|"
    r"ag|sa|nv|bv|s a|b v|n a)(?![\w])"
)
_REGIONAL = re.compile(r"(?<![\w])(?:india|in|global|services|solutions|technologies|technology)$")


def normalize_company_name(name: str) -> str:
    n = unicodedata.normalize("NFKC", name).lower()
    n = re.sub(r"&", " and ", n)
    n = re.sub(r"[^\w\s]", " ", n)  # drop punctuation except word chars
    return re.sub(r"\s+", " ", n).strip()


def _strip_legal(n: str) -> str:
    return re.sub(r"\s+", " ", _LEGAL.sub(" ", n)).strip()


class CompanyIndex:
    """Resolves free-text employer names (Adzuna, email alerts) to configured company ids."""

    def __init__(self, companies: Iterable[Company]):
        self._by_alias: dict[str, str] = {}
        self._display: dict[str, str] = {}
        for c in companies:
            self._display[c.id] = c.name
            for alias in (c.name, c.id.replace("-", " "), *c.aliases):
                self._by_alias.setdefault(normalize_company_name(alias), c.id)

    def resolve(self, name: str | None) -> str | None:
        if not name:
            return None
        n = normalize_company_name(name)
        candidates = [n, _strip_legal(n)]
        stripped = candidates[-1]
        while (shorter := _REGIONAL.sub("", stripped).strip()) and shorter != stripped:
            candidates.append(shorter)
            stripped = shorter
        for cand in candidates:
            if cand in self._by_alias:
                return self._by_alias[cand]
        return None

    def display(self, company_id: str | None, fallback: str | None = None) -> str:
        if company_id and company_id in self._display:
            return self._display[company_id]
        return (fallback or "Unknown company").strip()
