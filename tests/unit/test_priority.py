from types import SimpleNamespace

import pytest

from shadow_review import cohort, compare
from tests.unit.test_candidate import profile as profile_fixture
from tests.unit.test_candidate import save
from veyra.candidate import load_candidate
from veyra.config import load_config
from veyra.evaluate.explain import FIXTURE_NOW as NOW
from veyra.evaluate.explain import posting_from_dict
from veyra.evaluate.priority import ai_duty, priority, shortlist
from veyra.evaluate.shadow import assess
from veyra.normalize.posting import normalize_posting

profile = profile_fixture


@pytest.fixture
def judge(profile, tmp_path):
    cfg = load_config("config")
    person = load_candidate(save(tmp_path, profile))

    def run(title, text):
        raw = posting_from_dict(dict(title=title, description=text, locations=["Pune"]), stem="role", now=NOW)
        job = normalize_posting(raw, cfg)
        a = assess(job, person, cfg, now=NOW)
        return priority(job, a, person, now=NOW)

    return run


@pytest.mark.parametrize(
    "s",
    [
        "We help customers build with AI.",
        "You build with AI agents every day.",
        "Our AI company builds amazing products.",
        "Gartner says AI is changing how we build apps.",
    ],
)
def test_company_prose(s):
    assert not ai_duty(s)


def test_responsibility(judge):
    a = judge("Software Engineering Intern", "Build and test retrieval pipelines with LLMs.")
    assert a.domain == "AI / data" and a.lane == "check"
    assert "pipelines" in a.evidence
    assert judge("Software Engineering Intern", "We build AI products.").domain == "Software"


def test_cautions_not_rejections(judge):
    for title, jd in [
        ("SDE Intern", "Tier 1 college required."),
        ("C++ Developer Intern", "Build software."),
    ]:
        p = judge(title, jd)
        assert p.cautions and p.lane == "discovery"
    assert judge("ML Intern", "Minimum CGPA of 9.1/10.").lane == "exclude"
    assert judge("ML Intern", "Must have 3 years of professional experience.").lane == "exclude"


def fake(n, lane, root=None):
    rec = SimpleNamespace(
        veyra_id=str(n),
        probable_duplicate_of=root,
        notified_at=None,
        status="open",
        last_eval={"band": "below"},
    )
    return dict(job=str(n), run_at="run", record=rec, priority=SimpleNamespace(lane=lane))


def test_caps_and_empty():
    assert not shortlist([fake(1, "discovery"), fake(2, "exclude")])
    rows = [fake(0, "check"), fake(1, "check", "0"), fake(2, "check"), fake(3, "check")]
    assert [r["job"] for r in shortlist(rows)] == ["0", "2"]
    assert len(shortlist([fake(i, "apply") for i in range(16)])) == 10


def test_overlay_preserves_original_and_rejects_mismatches():
    labels = {("run", "1"): 2}
    context = dict(run_at="run", decisions=[dict(job="1", interest="maybe")])
    assert cohort(labels, [fake(1, "check")], context) == ({"1": 2}, {"1": 1})
    assert labels == {("run", "1"): 2}
    with pytest.raises(ValueError):
        cohort(labels, [fake(2, "check")], context)
    context["decisions"] *= 2
    with pytest.raises(ValueError):
        cohort(labels, [fake(1, "check")], context)


def test_missing_positive_counts_against_recall():
    rows = [fake(1, "check"), fake(2, "exclude")]
    scores = compare(rows, load_config("config"), {"1": 2, "2": 2})
    assert scores["shadow"]["recall@10"] == 0.5 and scores["v1"]["recall@10"] == 0
    assert scores["shadow"]["ndcg@10"] < 1
    assert "precision@5" not in scores["shadow"]
