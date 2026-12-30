from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
import respx
from pydantic import TypeAdapter

from veyra.clock import FixedClock
from veyra.config import load_config
from veyra.evaluate.explain import FIXTURE_NOW as NOW
from veyra.evaluate.explain import posting_from_dict
from veyra.evidence import EvidencePool, read_snapshots
from veyra.http import HttpClient
from veyra.models import RawPosting
from veyra.pilot import Pilot
from veyra.sources.registry import build_adapters


@pytest.fixture(scope="module")
def cfg():
    return Pilot.load().configure(load_config("config"), NOW.date())


def test_rotation_preserves_slots_and_budget():
    baseline = load_config("config")
    pilot = Pilot.load()
    seen = set()
    for day in range(8):
        cfg = pilot.configure(baseline, NOW.date() + timedelta(days=day))
        sources = cfg.sources.sources
        assert sources.adzuna.budget == baseline.sources.sources.adzuna.budget
        assert len(sources.adzuna.what) == len(baseline.sources.sources.adzuna.what)
        assert len(sources.workday.early_career_search_texts) == len(
            baseline.sources.sources.workday.early_career_search_texts
        )
        seen.update(sources.adzuna.what)
        assert sources.adzuna.verification_reserve == pilot.verification_reserve
    assert set(pilot.student_queries) <= seen
    assert len(baseline.sources.companies) + 5 == len(cfg.sources.companies)


@respx.mock
def test_pilot_fixtures(cfg):
    with HttpClient(cfg.sources.http, sleep=lambda _: None) as http:
        adapters = build_adapters(cfg, http, FixedClock(NOW), only=Pilot.load().boards())
        assert len(adapters) == 5
        for adapter in adapters:
            req = adapter.probe_requests()[0]
            slug = req.url.split("/")[-2 if adapter.kind == "greenhouse" else -1]
            path = Path("tests/fixtures/pilot") / f"{slug}-pilot.json"
            respx.get(req.url, params=req.params).respond(content=path.read_bytes())
            rows = list(adapter.list_postings())
            assert len(rows) == 2 and adapter.errors == 0
            assert all(r.description_text and r.locations_raw and r.url.startswith("https://") for r in rows)


def posting(**changes):
    p = posting_from_dict(
        dict(
            source="greenhouse:enterpret",
            title="ML Engineer",
            company_id="enterpret",
            locations=["Bengaluru"],
            description="4 years of professional experience required.",
            requisition_id="R1",
        ),
        stem="x",
        now=NOW,
    )
    return replace(p, **changes)


def test_same_day_history_and_no_later_leakage(cfg, tmp_path):
    snippet = posting(source="adzuna", description_is_partial=True, description_text="Python")
    full = posting(retrieved_at=NOW + timedelta(hours=1), extra={"end_date": "2027-01-10"})
    later = replace(snippet, retrieved_at=NOW + timedelta(hours=2))
    codec = TypeAdapter(RawPosting)
    (tmp_path / "sample.jsonl").write_bytes(b"\n".join(codec.dump_json(x) for x in [later, full, snippet]))
    early = EvidencePool.replay(read_snapshots(tmp_path), cfg, as_of=NOW)
    rec = next(iter(early.store))
    assert rec.last_eval["decision"] == "accept"
    pool = EvidencePool.replay(read_snapshots(tmp_path), cfg, as_of=later.retrieved_at)
    updated = pool.store.get(rec.veyra_id)
    assert len(pool.store) == 1 and len(updated.sources) == 2
    assert updated.last_eval["decision"] == "reject"
    assert updated.last_eval["evidence"]["deadline"] == "2027-01-10"
    assert pool.best[rec.veyra_id] == full
    assert pool.history[rec.veyra_id] == [snippet, full, later]


def test_conflicting_ids_survive_shared_urls_and_source_keys(cfg):
    a = posting()
    b = posting(requisition_id="R2")
    pool = EvidencePool.replay([a, b, a, b], cfg, as_of=NOW)
    assert len(pool.store) == 2
    assert all(len(rows) == 2 for rows in pool.history.values())


def test_probable_duplicate_is_never_evidence_transfer(cfg):
    a = posting()
    b = posting(
        source="email:linkedin", url="https://example.com/other", description_text=None, requisition_id=None
    )
    pool = EvidencePool.replay([a, b], cfg, as_of=NOW)
    assert len(pool.store) == 2
    assert {r.last_eval["evidence"]["quality"] for r in pool.store} == {"full", "missing"}
