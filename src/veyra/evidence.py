"""Rebuild a shadow pool from immutable local sightings, including rejected and superseded versions."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pydantic import TypeAdapter

from veyra.config import VeyraConfig
from veyra.dedupe import ingest
from veyra.models import RawPosting
from veyra.store.jsonl_store import JobStore

_CODEC = TypeAdapter(RawPosting)


@dataclass
class EvidencePool:
    store: JobStore = field(default_factory=JobStore)
    best: dict[str, RawPosting] = field(default_factory=dict)
    history: dict[str, list[RawPosting]] = field(default_factory=dict)

    @classmethod
    def replay(cls, postings: Iterable[RawPosting], cfg: VeyraConfig, *, as_of: datetime):
        pool = cls()
        for raw in sorted(postings, key=lambda r: r.retrieved_at):
            if raw.retrieved_at > as_of:
                break
            result = ingest(pool.store, raw, cfg, now=raw.retrieved_at, evidence_first=True)
            rec = result.record
            pool.history.setdefault(rec.veyra_id, []).append(raw)
            if result.evaluation_retained:
                pool.best[rec.veyra_id] = raw
        return pool


def read_snapshots(folder: Path) -> Iterable[RawPosting]:
    for file in sorted(folder.glob("*.jsonl")):
        with file.open("rb") as stream:
            for line in stream:
                if line.strip():
                    yield _CODEC.validate_json(line)
