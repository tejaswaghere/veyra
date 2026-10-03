"""`data/missed.yaml` recall (HANDOFF §4, §12, §14 M10; `veyra check-missed`).

For each relevant job you found elsewhere, did Veyra see it, and if so why wasn't it shown? A missed job is
matched to a stored (or archived) record by canonical URL, else by company (aliases resolved) plus a
near-identical title. Outcomes:

    shown       – it was in a digest (notified), so not really missed
    rejected    – seen, but the gate rejected it: the reason codes say why (tuning input)
    not shown   – seen, but below the digest bands / not yet sent / a suppressed duplicate
    not seen    – no source Veyra reads had it (coverage gap: add a source or company?)
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml
from rapidfuzz import fuzz

from veyra.config import VeyraConfig
from veyra.dedupe import TITLE_MATCH_MIN
from veyra.models import JobRecord
from veyra.normalize.posting import company_index
from veyra.normalize.urls import canonical_url


class MissedError(ValueError):
    pass


@dataclass(frozen=True)
class MissedEntry:
    url: str
    company: str | None = None
    title: str | None = None
    found_on: str | None = None
    date: date | None = None


@dataclass(frozen=True)
class MissedResult:
    entry: MissedEntry
    outcome: str  # shown | rejected | not shown | not seen
    record: JobRecord | None
    detail: str  # reason codes, band/fit, or a hint


def load_missed(path: Path | str) -> list[MissedEntry]:
    p = Path(path)
    if not p.exists():
        return []
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or []
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        line = f" line {mark.line + 1}" if mark is not None else ""
        raise MissedError(f"{p.name}{line}: not valid YAML ({getattr(e, 'problem', None) or e})") from None
    except ValueError as e:  # e.g. an impossible date such as 2026-13-01, read by YAML as a timestamp
        raise MissedError(f"{p.name}: {e} (dates are YYYY-MM-DD)") from None
    if not isinstance(data, list):
        raise MissedError(f"{p.name}: expected a list of entries")
    out = []
    for i, e in enumerate(data, 1):
        if not isinstance(e, dict) or not e.get("url"):
            raise MissedError(f"{p.name} entry {i}: needs a url")
        unknown = set(e) - {"url", "company", "title", "found_on", "date"}
        if unknown:
            raise MissedError(f"{p.name} entry {i}: unknown keys {sorted(unknown)}")
        d = e.get("date")
        try:
            d = d if isinstance(d, date) or d is None else date.fromisoformat(str(d))
        except ValueError:
            raise MissedError(f"{p.name} entry {i}: date must be YYYY-MM-DD, got {d!r}") from None
        out.append(MissedEntry(str(e["url"]), e.get("company"), e.get("title"), e.get("found_on"), d))
    return out


def _match(entry: MissedEntry, records: Sequence[JobRecord], cfg: VeyraConfig) -> JobRecord | None:
    url = canonical_url(entry.url)
    for rec in records:
        if rec.canonical_url == url or any(canonical_url(s.url) == url for s in rec.sources):
            return rec
    if not (entry.company and entry.title):
        return None
    cid = company_index(cfg).resolve(entry.company)
    best: tuple[tuple[float, float], JobRecord] | None = None
    title = entry.title.lower()
    for rec in records:
        same_company = (
            cid and rec.company_id == cid
        ) or rec.company_display.lower() == entry.company.strip().lower()
        if not same_company:
            continue
        # token_set_ratio is 100 when one title's words are a subset of the other's ("Data Scientist" vs
        # "Senior Data Scientist"); plain ratio breaks such ties toward the closest title
        score = (fuzz.token_set_ratio(title, rec.title.lower()), fuzz.ratio(title, rec.title.lower()))
        if score[0] >= TITLE_MATCH_MIN and (best is None or score > best[0]):
            best = (score, rec)
    return best[1] if best else None


def check_missed(
    entries: Iterable[MissedEntry], records: Iterable[JobRecord], cfg: VeyraConfig
) -> list[MissedResult]:
    pool = list(records)
    results = []
    for entry in entries:
        rec = _match(entry, pool, cfg)
        if rec is None:
            hint = (
                f"no source Veyra reads had it (found on {entry.found_on})"
                if entry.found_on
                else "no source had it"
            )
            results.append(MissedResult(entry, "not seen", None, hint))
            continue
        le = rec.last_eval
        if rec.notified_at is not None and not rec.baseline:
            results.append(MissedResult(entry, "shown", rec, f"in the digest of {rec.notified_at:%d %b}"))
        elif le.get("decision") == "reject":
            results.append(
                MissedResult(entry, "rejected", rec, ", ".join(le.get("reasons", [])) or "rejected")
            )
        else:
            why = f"band {le.get('band')}, fit {le.get('fit')}"
            if rec.baseline:
                why = "already open at the baseline run (recorded as seen, not sent)"
            elif rec.probable_duplicate_of:
                why = f"shown as its duplicate {rec.probable_duplicate_of}"
            elif rec.notified_at is None and le.get("band") != "below":
                why = f"{why}; not sent yet"
            results.append(MissedResult(entry, "not shown", rec, why))
    return results


def recall_line(results: Sequence[MissedResult]) -> str:
    if not results:
        return "Missed jobs: none logged (data/missed.yaml)."
    seen = sum(1 for r in results if r.outcome != "not seen")
    shown = sum(1 for r in results if r.outcome == "shown")
    return (f"Missed jobs: {len(results)} logged · Veyra saw {seen} ({seen * 100 // len(results)}% recall) · "
            f"{shown} were in a digest")  # fmt: skip


def results_table(results: Sequence[MissedResult]) -> str:
    """The `veyra check-missed` view."""
    lines = [recall_line(results)]
    for r in results:
        who = " — ".join(x for x in (r.entry.title, r.entry.company) if x) or r.entry.url
        vid = f" [{r.record.veyra_id}]" if r.record else ""
        lines.append(f"  {r.outcome:<9}  {who}{vid}: {r.detail}")
    return "\n".join(lines)
