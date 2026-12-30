import json
import sys
from datetime import timedelta

from pydantic import TypeAdapter

import calibrate
import opportunities
from tests.unit.test_candidate import profile as profile_fixture
from tests.unit.test_candidate import save
from tests.unit.test_pilot import NOW, posting
from veyra.config import load_config
from veyra.models import RawPosting
from veyra.pilot import Discovery, Pilot
from veyra.store.outcomes import import_file

profile = profile_fixture


def test_isolated_cohort():
    cfg = Pilot.load().configure(load_config("config"), NOW.date())
    extra = Discovery.load()
    names = {f"{c.source.type}:{c.id}" for c in cfg.sources.companies}
    assert not names.intersection(extra.boards())
    assert len(extra.configure(cfg).sources.companies) == len(cfg.sources.companies) + len(extra.boards())


def test_leads_and_programs(monkeypatch, profile, tmp_path):
    root = tmp_path / "private"
    for tool in [opportunities, calibrate]:
        monkeypatch.setattr(tool, "ROOT", root)
    monkeypatch.setattr(opportunities, "load_applications", lambda _: [])
    monkeypatch.setattr(sys, "argv", ["opportunities"])
    for folder in ["pilot", "discovery"]:
        (root / folder).mkdir(parents=True)
    save(tmp_path, profile).rename(root / "candidate.yaml")
    internship = posting(
        title="Software Engineer Intern",
        description_text="Build AI models and test software.",
        published_at=NOW - timedelta(days=91),
        url="https://job-boards.greenhouse.io/enterpret/jobs/123",
    )
    prog = posting(
        title="Software Developer 2027 Leadership Development Program",
        source="lever:ion-group",
        company_id="ion-group",
        url="https://jobs.lever.co/ion/123",
        description_text="Design software in a team working with banks.",
    )
    codec = TypeAdapter(RawPosting)
    (root / "pilot" / "day.jsonl").write_bytes(codec.dump_json(internship))
    (root / "discovery" / "day.jsonl").write_bytes(codec.dump_json(prog))
    opportunities.main()
    page = (root / "opportunities.html").read_text(encoding="utf8")
    data = json.loads(page.split("const data=")[1].split(";\nconst $")[0])
    assert len(data["programs"]) == len(data["selected"]) == 1
    assert data["cards"][0]["lane"] == "check"
    assert "90 days" in data["cards"][0]["concerns"][0]
    assert not (root / "trial").exists()
    assert "SENSITIVE" not in page
    path = root / "test.jsonl"
    path.write_text(
        json.dumps(
            dict(id="private_event", kind="applied", job=data["programs"][0], at="2020-01-01T00:00:00Z")
        )
    )
    assert len(import_file(root, path)) == 1
    opportunities.main()
    assert '"programs": []' in (root / "opportunities.html").read_text(encoding="utf8")
