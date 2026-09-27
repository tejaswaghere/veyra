"""HANDOFF §13 'Telegram': snapshots of a normal digest, the empty heartbeat and the backlog; the >4,000
split; HTML escaping; the Adzuna attribution line; freshness icons; show_gaps."""

from __future__ import annotations

import copy
import dataclasses
import re
from datetime import timedelta

from tests.unit.digest.conftest import NOW, assert_snapshot, health_list
from veyra.config import VeyraConfig
from veyra.dedupe import backlog
from veyra.digest.render import MAX_MESSAGE_CHARS, freshness, render_backlog, render_digest
from veyra.models import JobRecord, SourceRef
from veyra.store.jsonl_store import JobStore


def test_normal_digest_snapshot(shown, cfg: VeyraConfig) -> None:
    messages = render_digest(shown, health_list(), cfg, now=NOW, eligible=31, attached=True)
    assert len(messages) == 1
    assert_snapshot("digest_normal", messages[0])


def test_empty_heartbeat_snapshot(cfg: VeyraConfig) -> None:
    (message,) = render_digest([], health_list(), cfg, now=NOW, eligible=0, attached=False)
    assert message.startswith("<b>Veyra · Morning Radar</b> — Thu 24 Sep — 0 new relevant jobs today · ")
    assert_snapshot("digest_empty", message)


def test_backlog_snapshot(store: JobStore, cfg: VeyraConfig) -> None:
    (message,) = render_backlog(backlog(store), health_list(), cfg, now=NOW)
    assert_snapshot("backlog", message)


def _clone(rec: JobRecord, n: int, **changes) -> JobRecord:
    c = copy.deepcopy(rec)
    c.veyra_id = f"vy_{n:010d}"
    c.title = f"{rec.title} #{n} " + "x" * 120
    for k, v in changes.items():
        setattr(c, k, v)
    return c


def test_long_digest_splits_on_entry_boundaries(shown, cfg: VeyraConfig) -> None:
    strong = next(r for r in shown if r.last_eval["band"] == "strong")
    many = [_clone(strong, n) for n in range(60)]
    cfg_all = dataclasses.replace(
        cfg,
        rules=cfg.rules.model_copy(update={"digest": cfg.rules.digest.model_copy(update={"top_n": 60})}),
    )
    messages = render_digest(many, health_list(), cfg_all, now=NOW, eligible=60, attached=True)
    assert len(messages) > 1
    assert all(len(m) <= MAX_MESSAGE_CHARS for m in messages)
    for rec in many:  # each job appears in exactly one message …
        assert sum(rec.veyra_id in m for m in messages) == 1
    for m in messages:  # … and no entry is cut: each numbered title line has its Apply link alongside
        assert len(re.findall(r"(?m)^\d+\. ", m)) == m.count(">Apply</a>")
    assert sum(m.count(">Apply</a>") for m in messages) == 60
    assert messages[0].startswith("<b>Veyra · Morning Radar</b>") and "📊 Sources" in messages[-1]


def test_html_escaping(shown, cfg: VeyraConfig) -> None:
    rec = copy.deepcopy(shown[0])
    rec.company_display, rec.title, rec.locations = "R&D <Pune>", 'Engineer "AI" <b>', ["Pune & <Kharadi>"]
    rec.sources = [SourceRef("greenhouse:x", "1", 'https://x.example/j?a=1&b="2"', NOW, NOW)]
    (message,) = render_digest([rec], health_list(), cfg, now=NOW, eligible=1, attached=False)
    assert "R&amp;D &lt;Pune&gt;" in message and "<Pune>" not in message
    assert "Engineer &quot;AI&quot; &lt;b&gt;" in message
    assert "Pune &amp; &lt;Kharadi&gt;" in message
    assert '<a href="https://x.example/j?a=1&amp;b=&quot;2&quot;">Apply</a>' in message


def test_adzuna_attribution_only_when_an_adzuna_job_is_shown(shown, cfg: VeyraConfig) -> None:
    shown = [r for r in shown if not any(s.source == "adzuna" for s in r.sources)]  # golden case 27 is Adzuna
    (plain,) = render_digest(shown, health_list(), cfg, now=NOW, eligible=5, attached=True)
    assert "Jobs by Adzuna." not in plain
    adz = copy.deepcopy(shown[0])
    adz.sources = [SourceRef("adzuna", "a1", "https://www.adzuna.in/details/1", NOW, NOW)]
    (message,) = render_digest([*shown, adz], health_list(), cfg, now=NOW, eligible=6, attached=True)
    assert "📎 Full list attached (6 eligible). Jobs by Adzuna." in message


def test_direct_ats_link_preferred_over_aggregator(shown, cfg: VeyraConfig) -> None:
    rec = copy.deepcopy(shown[0])
    rec.sources = [SourceRef("adzuna", "a", "https://adzuna.example/1", NOW, NOW),
                   SourceRef("workday:redhat", "w", "https://redhat.example/job/1", NOW, NOW)]  # fmt: skip
    (message,) = render_digest([rec], [], cfg, now=NOW, eligible=1, attached=False)
    assert 'href="https://redhat.example/job/1"' in message


def test_freshness_tiers(shown, cfg: VeyraConfig) -> None:
    rec = copy.deepcopy(shown[0])
    rec.last_eval = {**rec.last_eval, "urgency_basis": "published"}
    icons = []
    for hours in (3, 40, 100, 200):
        rec.published_at = NOW - timedelta(hours=hours)
        icons.append(freshness(rec, cfg, NOW).label(detailed=True))
    assert icons == ["🟢 posted today", "🟡 2d", "⚪ 4d", "🟤 8d"]
    rec.last_eval = {**rec.last_eval, "urgency_basis": "unknown"}
    assert freshness(rec, cfg, NOW).label(detailed=False) == "▫️ age unknown"


def test_show_gaps_off_hides_the_skills_line(shown, cfg: VeyraConfig) -> None:
    no_gaps = dataclasses.replace(
        cfg,
        rules=cfg.rules.model_copy(
            update={"digest": cfg.rules.digest.model_copy(update={"show_gaps": False})}
        ),
    )
    (on,) = render_digest(shown, [], cfg, now=NOW, eligible=1, attached=False)
    (off,) = render_digest(shown, [], no_gaps, now=NOW, eligible=1, attached=False)
    assert "✓ " in on and "✓ " not in off


def test_review_list_is_capped(shown, cfg: VeyraConfig) -> None:
    review = [r for r in shown if r.last_eval["band"] == "review"]
    assert review
    many = [_clone(review[0], n) for n in range(9)]
    (message,) = render_digest(many, [], cfg, now=NOW, eligible=9, attached=False)
    assert "🔎 <b>Review</b> (9):" in message and "· +4 more" in message
