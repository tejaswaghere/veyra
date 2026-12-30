"""Deduplication against JSONL state and record upkeep (HANDOFF §10, §11).

`ingest()` is the runner-facing step: normalise → match against the store (4 layers) → evaluate with the
record's first_seen_at → create or update the JobRecord. It touches nothing but the in-memory store.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from rapidfuzz import fuzz

from veyra.config import VeyraConfig
from veyra.evaluate.pipeline import BAND_ORDER, Breakdown, evaluate, to_last_eval
from veyra.evaluate.urgency import best_date
from veyra.models import Band, DatePrecision, JobRecord, NormalizedJob, RawPosting, SourceRef
from veyra.normalize.dates import parse_deadline, parse_iso
from veyra.normalize.locations import is_placeholder
from veyra.normalize.posting import normalize_posting
from veyra.store.jsonl_store import JobStore

TITLE_MATCH_MIN = 92
DUPLICATE_MAX_DAYS = 7
AGGREGATOR_KINDS = frozenset({"email", "adzuna"})  # a direct-ATS link is preferred over these

Layer = Literal["source", "url", "req", "identity"]


def source_kind(source: str) -> str:
    return source.split(":", 1)[0]


def identity_key(job: NormalizedJob) -> str:
    """`company_id|req_id_norm`, else the canonical URL, else `source|source_job_id`."""
    if job.company_id and job.req_id_norm:
        return f"{job.company_id}|{job.req_id_norm}"
    if job.canonical_url:
        return job.canonical_url
    return f"{job.raw.source}|{job.raw.source_job_id}"


def make_veyra_id(identity: str) -> str:
    return "vy_" + hashlib.sha1(identity.encode("utf-8")).hexdigest()[:10]


def description_hash(text: str | None) -> str | None:
    if not text or not text.strip():
        return None
    return hashlib.sha1(re.sub(r"\s+", " ", text.strip()).encode("utf-8")).hexdigest()[:16]


def job_cities(job: NormalizedJob) -> list[str]:
    """Display locations: city when known, else the raw text; Workday "2 Locations" placeholders dropped."""
    return list(dict.fromkeys(loc.city or loc.raw for loc in job.locations if not is_placeholder(loc.raw)))


# ── matching ──────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Match:
    veyra_id: str | None  # the record this posting belongs to
    layer: Layer | None
    probable_duplicate_of: str | None = None  # layer 4: a new record that points at this one


def _record_date(rec: JobRecord) -> datetime:
    return rec.published_at or rec.first_seen_at


def _probable_duplicate(store: JobStore, job: NormalizedJob, job_date: datetime) -> str | None:
    """Layer 4: different source kinds, same company, near-identical title, a shared city, dates ≤ 7 days
    apart and no conflicting req ids. Only root records are candidates, so every condition is checked against
    the record the new one will point at (never inherited through another duplicate)."""
    if not job.company_id:
        return None
    kind = source_kind(job.raw.source)
    cities = {c.lower() for c in job_cities(job)}
    best: tuple[float, str] | None = None
    for rec in store:
        if rec.probable_duplicate_of or rec.company_id != job.company_id:
            continue
        if kind in {source_kind(r.source) for r in rec.sources}:
            continue
        if not cities & {c.lower() for c in rec.locations}:
            continue
        if abs(_record_date(rec) - job_date) > timedelta(days=DUPLICATE_MAX_DAYS):
            continue
        if job.req_id_norm and rec.req_ids and job.req_id_norm not in rec.req_ids:
            continue
        score = fuzz.token_set_ratio(job.raw.title.lower(), rec.title.lower())
        if score >= TITLE_MATCH_MIN and (best is None or score > best[0]):
            best = (score, rec.veyra_id)
    return best[1] if best else None


def match(store: JobStore, job: NormalizedJob, *, job_date: datetime, strict: bool = False) -> Match:
    """Layers in order, first hit wins (§10). Layers 1–3 attach the posting to an existing record; layer 4
    only links a new record to its probable duplicate. Two records of the same source kind are never merged
    by layers 3–4 unless their req ids match exactly (layer 4 requires different kinds)."""
    raw = job.raw

    def compatible(vid: str) -> bool:
        if not strict:
            return True
        rec = store.records[vid]
        if job.company_id and rec.company_id and job.company_id != rec.company_id:
            return False
        return not (job.req_id_norm and rec.req_ids and job.req_id_norm not in rec.req_ids)

    if (vid := store.by_source_key.get((raw.source, raw.source_job_id))) and compatible(vid):
        return Match(vid, "source")
    if (vid := store.by_url.get(job.canonical_url)) and compatible(vid):
        return Match(vid, "url")
    if job.company_id and job.req_id_norm and (vid := store.by_req.get((job.company_id, job.req_id_norm))):
        return Match(vid, "req")
    if (vid := make_veyra_id(identity_key(job))) in store.records and compatible(vid):
        return Match(vid, "identity")  # same identity key → by definition the same job
    if strict and (vid := _collision_id(job)) in store.records and compatible(vid):
        return Match(vid, "identity")
    return Match(None, None, _probable_duplicate(store, job, job_date))


def _collision_id(job: NormalizedJob) -> str:
    return make_veyra_id(f"{job.company_id}|{job.raw.source}|{job.raw.source_job_id}|{job.req_id_norm}")


# ── ingest ────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class Ingested:
    record: JobRecord
    breakdown: Breakdown
    created: bool
    layer: Layer | None
    jd_text: str | None  # JD to put in today's archive: accept/review jobs whose JD is new or changed
    evaluation_retained: bool = True


def _published(job: NormalizedJob) -> tuple[datetime | None, DatePrecision]:
    at, _ = best_date(job, first_seen_at=None, baseline=False)
    if at is None:
        return None, DatePrecision.UNKNOWN
    if job.raw.published_at is None:
        return at, DatePrecision.RELATIVE  # parsed from Workday "Posted N Days Ago"
    return at, job.raw.published_precision


def _touch_source(rec: JobRecord, raw: RawPosting, now: datetime) -> None:
    for ref in rec.sources:
        if (ref.source, ref.source_job_id) == (raw.source, raw.source_job_id):
            if now >= ref.last_seen_at:
                ref.last_seen_at, ref.url = now, raw.url
            return
    rec.sources.append(SourceRef(raw.source, raw.source_job_id, raw.url, first_seen_at=now, last_seen_at=now))


def _evidence(raw: RawPosting, now: datetime) -> dict:
    text = (raw.description_text or "").strip()
    quality = "missing" if not text else "partial" if raw.description_is_partial else "full"
    direct = source_kind(raw.source) not in AGGREGATOR_KINDS
    deadline = parse_deadline(text)
    for field in ("posting_expiry_date", "end_date"):
        value = raw.extra.get(field)
        if isinstance(value, str) and (at := parse_iso(value).at):
            deadline = at.date()
            break
    return {
        "source": raw.source,
        "quality": quality,
        "direct": direct,
        "observed_at": now.isoformat(),
        "last_verified_at": now.isoformat() if direct and quality == "full" else None,
        "deadline": deadline.isoformat() if deadline else None,
        "missing": [] if quality == "full" else ["complete_description"],
        "reason": None if quality == "full" else ("discovery_only" if not direct else "no_complete_text"),
    }


def _prefer_incoming(rec: JobRecord, incoming: dict) -> bool:
    old = rec.last_eval.get("evidence")
    if not old:
        flags = rec.last_eval.get("flags", [])
        old = {
            "quality": "missing"
            if not rec.description_hash
            else "partial"
            if "partial_jd" in flags
            else "full",
            "direct": not _is_aggregator(rec),
        }

    def priority(item):
        return (("missing", "partial", "full").index(item["quality"]), item["direct"])

    if priority(incoming) != priority(old):
        return priority(incoming) > priority(old)
    return "observed_at" not in old or datetime.fromisoformat(
        incoming["observed_at"]
    ) >= datetime.fromisoformat(old["observed_at"])


def ingest(
    store: JobStore,
    raw: RawPosting,
    cfg: VeyraConfig,
    *,
    now: datetime,
    baseline: bool = False,
    evidence_first: bool = False,
) -> Ingested:
    job = normalize_posting(raw, cfg)
    published, precision = _published(job)
    m = match(store, job, job_date=published or now, strict=evidence_first)
    rec = store.get(m.veyra_id) if m.veyra_id else None

    b = evaluate(job, cfg, now=now, first_seen_at=rec.first_seen_at if rec else now, baseline=baseline)
    last_eval = to_last_eval(b, cfg, evaluated_at=now)
    dhash = description_hash(raw.description_text)

    if evidence_first:
        last_eval["evidence"] = _evidence(raw, now)
    if rec is None:
        vid = make_veyra_id(identity_key(job))
        if evidence_first and vid in store.records:
            vid = _collision_id(job)
            if vid in store.records:
                raise ValueError("conflicting job identities")
        rec = JobRecord(
            veyra_id=vid,
            company_id=job.company_id,
            company_display=job.company_display,
            title=raw.title,
            locations=job_cities(job),
            best_tier=job.best_tier,
            canonical_url=job.canonical_url,
            req_ids=[job.req_id_norm] if job.req_id_norm else [],
            published_at=published,
            published_precision=precision,
            first_seen_at=now,
            last_seen_at=now,
            sources=[SourceRef(raw.source, raw.source_job_id, raw.url, first_seen_at=now, last_seen_at=now)],
            probable_duplicate_of=m.probable_duplicate_of,
            status="open",
            missing_full_runs=0,
            description_hash=dhash,
            last_eval=last_eval,
            notified_at=now if baseline else None,
            baseline=baseline,
        )
        store.add(rec)
        created, jd_changed = True, dhash is not None
    else:
        accept = (
            _prefer_incoming(rec, last_eval["evidence"])
            if evidence_first
            else (dhash is not None or "no_jd" in rec.last_eval.get("flags", ["no_jd"]))
        )
        _touch_source(rec, raw, now)
        if evidence_first and not accept:
            rec.last_seen_at = max(now, rec.last_seen_at)
            if job.req_id_norm and job.req_id_norm not in rec.req_ids:
                rec.req_ids.append(job.req_id_norm)
            store.index(rec)
            return Ingested(rec, b, False, m.layer, None, evaluation_retained=False)
        if evidence_first:
            rec.title = raw.title
            rec.company_id = job.company_id or rec.company_id
            if job.company_id:
                rec.company_display = job.company_display
            if published and last_eval["evidence"]["direct"]:
                rec.published_at, rec.published_precision = published, precision
        rec.last_seen_at, rec.status, rec.missing_full_runs = max(now, rec.last_seen_at), "open", 0
        if job.req_id_norm and job.req_id_norm not in rec.req_ids:
            rec.req_ids.append(job.req_id_norm)
        rec.locations = list(dict.fromkeys([*rec.locations, *job_cities(job)]))
        if job.best_tier is not None and (rec.best_tier is None or job.best_tier < rec.best_tier):
            rec.best_tier = job.best_tier
        if rec.published_at is None and published is not None:
            rec.published_at, rec.published_precision = published, precision
        # A JD-less sighting (e.g. an alert email) must not overwrite an evaluation made with the full JD.
        if accept:
            rec.last_eval = last_eval
        jd_changed = dhash is not None and dhash != rec.description_hash
        if dhash is not None:
            rec.description_hash = dhash
        if baseline and rec.notified_at is None:
            rec.notified_at, rec.baseline = now, True
        store.index(rec)
        created = False

    archive_jd = jd_changed and last_eval["decision"] in ("accept", "review")
    return Ingested(rec, b, created, m.layer, raw.description_text if archive_jd else None, created or accept)


# ── selection ─────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Selection:
    shown: list[JobRecord]  # new jobs for the digest, each probable-duplicate pair once
    suppressed: list[JobRecord]  # the other half of a shown or already-notified pair; marked notified too

    @property
    def to_mark(self) -> list[JobRecord]:
        return [*self.shown, *self.suppressed]


def _is_aggregator(rec: JobRecord) -> bool:
    return all(source_kind(ref.source) in AGGREGATOR_KINDS for ref in rec.sources)


def select_new(store: JobStore) -> Selection:
    """Open, never-notified jobs in a digest band (strong/good/review). A probable-duplicate pair is shown
    once, preferring the direct-ATS record; if one half was notified earlier, the other is suppressed."""
    pending = [
        r
        for r in store
        if r.notified_at is None and r.status == "open" and r.last_eval.get("band", "below") != Band.BELOW
    ]
    clusters: dict[str, list[JobRecord]] = {}
    for rec in pending:
        clusters.setdefault(rec.probable_duplicate_of or rec.veyra_id, []).append(rec)

    shown, suppressed = [], []
    for root_id, members in sorted(clusters.items()):
        root = store.get(root_id)
        if root is not None and root.notified_at is not None:
            suppressed += members
            continue
        members.sort(key=lambda r: (_is_aggregator(r), -r.last_eval.get("fit", 0), r.veyra_id))
        shown.append(members[0])
        suppressed += members[1:]
    return Selection(shown, suppressed)


def digest_order(records: list[JobRecord], cfg: VeyraConfig) -> list[JobRecord]:
    """§8: (band, −rank, −fit, company, title) for `band_then_rank`; −rank alone for `rank`."""
    if cfg.rules.ordering == "rank":
        return sorted(records, key=lambda r: -r.last_eval["rank"])
    return sorted(
        records,
        key=lambda r: (
            BAND_ORDER[Band(r.last_eval["band"])],
            -r.last_eval["rank"],
            -r.last_eval["fit"],
            r.company_display.lower(),
            r.title.lower(),
        ),
    )


def backlog(store: JobStore, limit: int = 10) -> list[JobRecord]:
    """Baseline run's one-time "Backlog": the top open STRONG/GOOD jobs, best first."""
    top = [
        r
        for r in store
        if r.status == "open"
        and r.last_eval.get("band") in (Band.STRONG, Band.GOOD)
        and not r.probable_duplicate_of
    ]
    top.sort(
        key=lambda r: (
            BAND_ORDER[Band(r.last_eval["band"])],
            -r.last_eval["rank"],
            -r.last_eval["fit"],
            r.company_display.lower(),
            r.title.lower(),
        )
    )
    return top[:limit]
