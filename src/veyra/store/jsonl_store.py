"""JSONL state on the `veyra-state` branch (HANDOFF §11).

    state/jobs.jsonl                 one JobRecord per line, sorted by veyra_id, keys sorted, UTC ISO-8601
    state/archive/YYYY-MM.jsonl      records not seen for 60 days, by month of last_seen_at
    state/jd/YYYY-MM-DD.jsonl.gz     JD text of accept/review jobs: {veyra_id, text}, one file per day
    state/runs.jsonl                 one summary line per run

Every rewrite goes through a temp file + rename, so a crash never leaves a half-written file.
"""

from __future__ import annotations

import gzip
import io
import json
import os
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from veyra.models import DatePrecision, JobRecord, SourceRef
from veyra.normalize.urls import canonical_url

JOBS_FILE = "jobs.jsonl"
RUNS_FILE = "runs.jsonl"
ARCHIVE_DIR = "archive"
JD_DIR = "jd"
ARCHIVE_AFTER_DAYS = 60
CLOSED_AFTER_MISSING_RUNS = 3

_DATETIME_FIELDS = ("published_at", "first_seen_at", "last_seen_at", "notified_at")


# ── serialisation ──────────────────────────────────────────────────────────────────────────────────────────


def _iso(dt: datetime | None) -> str | None:
    return None if dt is None else dt.astimezone(UTC).isoformat()


def _parse_dt(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value).astimezone(UTC)


def record_to_dict(rec: JobRecord) -> dict[str, Any]:
    d = asdict(rec)
    for name in _DATETIME_FIELDS:
        d[name] = _iso(getattr(rec, name))
    d["published_precision"] = rec.published_precision.value
    d["sources"] = [
        {**asdict(ref), "first_seen_at": _iso(ref.first_seen_at), "last_seen_at": _iso(ref.last_seen_at)}
        for ref in rec.sources
    ]
    return d


def record_from_dict(d: Mapping[str, Any]) -> JobRecord:
    d = dict(d)
    for name in _DATETIME_FIELDS:
        d[name] = _parse_dt(d[name])
    d["published_precision"] = DatePrecision(d["published_precision"])
    d["sources"] = [
        SourceRef(
            source=s["source"],
            source_job_id=s["source_job_id"],
            url=s["url"],
            first_seen_at=_parse_dt(s["first_seen_at"]),  # type: ignore[arg-type]
            last_seen_at=_parse_dt(s["last_seen_at"]),  # type: ignore[arg-type]
        )
        for s in d["sources"]
    ]
    return JobRecord(**d)


def _dumps(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _records_bytes(records: Iterable[JobRecord]) -> bytes:
    lines = [_dumps(record_to_dict(r)) for r in sorted(records, key=lambda r: r.veyra_id)]
    return "".join(line + "\n" for line in lines).encode("utf-8")


def _read_records(path: Path) -> list[JobRecord]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as fh:
        return [record_from_dict(json.loads(line)) for line in fh if line.strip()]


# ── the store ──────────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class JobStore:
    """`dict[veyra_id, JobRecord]` plus the secondary indexes dedupe needs (§10 layers 1–3)."""

    records: dict[str, JobRecord] = field(default_factory=dict)
    by_source_key: dict[tuple[str, str], str] = field(default_factory=dict)
    by_url: dict[str, str] = field(default_factory=dict)
    by_req: dict[tuple[str, str], str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for rec in self.records.values():
            self.index(rec)

    def __len__(self) -> int:
        return len(self.records)

    def __iter__(self) -> Iterator[JobRecord]:
        return iter(self.records.values())

    def get(self, veyra_id: str) -> JobRecord | None:
        return self.records.get(veyra_id)

    def add(self, rec: JobRecord) -> None:
        if rec.veyra_id in self.records:
            raise ValueError(f"duplicate veyra_id {rec.veyra_id}")
        self.records[rec.veyra_id] = rec
        self.index(rec)

    def index(self, rec: JobRecord) -> None:
        """(Re)index a record; call after adding a SourceRef or req id to it. Existing keys are not moved."""
        vid = rec.veyra_id
        self.by_url.setdefault(rec.canonical_url, vid)
        for ref in rec.sources:
            self.by_source_key.setdefault((ref.source, ref.source_job_id), vid)
            self.by_url.setdefault(canonical_url(ref.url), vid)
        if rec.company_id:
            for req in rec.req_ids:
                self.by_req.setdefault((rec.company_id, req), vid)

    def remove(self, veyra_id: str) -> JobRecord:
        rec = self.records.pop(veyra_id)
        for idx in (self.by_source_key, self.by_url, self.by_req):
            for key in [k for k, v in idx.items() if v == veyra_id]:
                del idx[key]
        return rec

    def find_by_url(self, url: str) -> JobRecord | None:
        vid = self.by_url.get(canonical_url(url))
        return self.records.get(vid) if vid else None

    # persistence

    @classmethod
    def load(cls, state_dir: Path | str) -> JobStore:
        recs = _read_records(Path(state_dir) / JOBS_FILE)
        return cls(records={r.veyra_id: r for r in recs})

    def save(self, state_dir: Path | str) -> None:
        _atomic_write(Path(state_dir) / JOBS_FILE, _records_bytes(self.records.values()))


# ── lifecycle: closure inference, archive, notification ───────────────────────────────────────────────────


def infer_closures(store: JobStore, *, full_ok_sources: Iterable[str], seen: Iterable[str]) -> list[str]:
    """After a run: records listed by a FULL source whose run was `ok`, but not seen this run, count one
    more missing run; at 3 they become `closed_suspected`. Sources that failed, were partial, or only search
    or stream never imply a closure. (Reappearing records are reset to `open` when ingested.)

    Returns the ids newly marked closed_suspected."""
    full_ok, seen_ids = set(full_ok_sources), set(seen)
    closed = []
    for rec in store:
        if rec.veyra_id in seen_ids or not any(ref.source in full_ok for ref in rec.sources):
            continue
        rec.missing_full_runs += 1
        if rec.missing_full_runs >= CLOSED_AFTER_MISSING_RUNS and rec.status == "open":
            rec.status = "closed_suspected"
            closed.append(rec.veyra_id)
    return closed


def archive_path(state_dir: Path | str, month: date | datetime) -> Path:
    return Path(state_dir) / ARCHIVE_DIR / f"{month:%Y-%m}.jsonl"


def archive_stale(store: JobStore, state_dir: Path | str, *, now: datetime) -> list[str]:
    """Move records whose last_seen_at is older than 60 days to archive/YYYY-MM.jsonl (month of last_seen_at).

    Archive files are merged by veyra_id and rewritten sorted, so re-running after a crash between the archive
    write and the jobs.jsonl save never duplicates a line. Call `store.save()` afterwards."""
    cutoff = now - timedelta(days=ARCHIVE_AFTER_DAYS)
    stale = [r for r in store if r.last_seen_at < cutoff]
    by_month: dict[str, list[JobRecord]] = {}
    for rec in stale:
        by_month.setdefault(f"{rec.last_seen_at:%Y-%m}", []).append(rec)
    for month, recs in by_month.items():
        path = Path(state_dir) / ARCHIVE_DIR / f"{month}.jsonl"
        merged = {r.veyra_id: r for r in _read_records(path)}
        merged.update({r.veyra_id: r for r in recs})
        _atomic_write(path, _records_bytes(merged.values()))
    for rec in stale:
        store.remove(rec.veyra_id)
    return sorted(r.veyra_id for r in stale)


def iter_archived(state_dir: Path | str) -> Iterator[JobRecord]:
    for path in sorted((Path(state_dir) / ARCHIVE_DIR).glob("*.jsonl"), reverse=True):
        yield from _read_records(path)


def read_runs(state_dir: Path | str) -> list[dict[str, Any]]:
    path = Path(state_dir) / RUNS_FILE
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def find_archived(state_dir: Path | str, veyra_id: str) -> JobRecord | None:
    for path in sorted((Path(state_dir) / ARCHIVE_DIR).glob("*.jsonl"), reverse=True):
        for rec in _read_records(path):
            if rec.veyra_id == veyra_id:
                return rec
    return None


def deliver(records: Iterable[JobRecord], send: Callable[[], object], *, now: datetime) -> bool:
    """Notification ordering (§11): send first, and set `notified_at` only if the send succeeded.

    A failing send leaves every record un-notified, so the jobs are retried on the next run."""
    recs = list(records)
    try:
        send()
    except Exception:
        return False
    for rec in recs:
        rec.notified_at = now
    return True


def append_run(state_dir: Path | str, summary: Mapping[str, Any]) -> None:
    path = Path(state_dir) / RUNS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(_dumps(summary) + "\n")


# ── JD archive (write-once per day) ────────────────────────────────────────────────────────────────────────


def jd_path(state_dir: Path | str, day: date) -> Path:
    return Path(state_dir) / JD_DIR / f"{day:%Y-%m-%d}.jsonl.gz"


def _gzip_lines(entries: Mapping[str, str]) -> bytes:
    buf = io.BytesIO()
    # mtime=0 and no filename: the same entries always produce the same bytes (stable git blobs)
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0) as gz:
        for vid in sorted(entries):
            gz.write((_dumps({"veyra_id": vid, "text": entries[vid]}) + "\n").encode("utf-8"))
    return buf.getvalue()


def read_jd_day(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return {d["veyra_id"]: d["text"] for d in (json.loads(line) for line in fh if line.strip())}


def write_jd_day(state_dir: Path | str, day: date, entries: Mapping[str, str]) -> bool:
    """Write the day's JD file. Files for other days are never touched. A same-day re-run adds only the ids
    missing from the day's file (existing texts win) and leaves the file byte-identical when nothing is new.

    Returns True when the file was written."""
    path = jd_path(state_dir, day)
    existing = read_jd_day(path)
    new = {vid: text for vid, text in entries.items() if vid not in existing}
    if not new:
        return False
    _atomic_write(path, _gzip_lines({**existing, **new}))
    return True


def load_jd(state_dir: Path | str, veyra_id: str) -> str | None:
    """The most recently archived JD text for a job, or None."""
    for path in sorted((Path(state_dir) / JD_DIR).glob("*.jsonl.gz"), reverse=True):
        text = read_jd_day(path).get(veyra_id)
        if text is not None:
            return text
    return None
