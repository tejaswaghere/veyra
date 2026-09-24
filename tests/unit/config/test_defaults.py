from __future__ import annotations

from pathlib import Path

from tests.unit.config.conftest import CONFIG_DIR, mutate
from veyra.cli import main
from veyra.config import load_config


def test_default_config_validates() -> None:
    cfg = load_config(CONFIG_DIR)
    assert cfg.profile.candidate.batch_year == 2027
    assert cfg.rules.bands.strong == 80
    fit = cfg.rules.fit
    assert fit.role_points.primary + fit.experience_points.max_points() + fit.skills.max_points == 100
    assert len(cfg.sources.companies) == 48


def test_default_companies_match_v1_source_assignments() -> None:
    """HANDOFF §3.3: Workday ×16, Greenhouse ×2, Lever ×1, Jibe ×2, everything else `none`."""
    companies = {c.id: c for c in load_config(CONFIG_DIR).sources.companies}
    by_type: dict[str, set[str]] = {}
    for c in companies.values():
        by_type.setdefault(c.source.type, set()).add(c.id)
    assert by_type["workday"] == {
        "nvidia", "redhat", "broadcom", "cohesity", "arctera", "crowdstrike", "mastercard", "fiserv",
        "barclays", "deutsche-bank", "citi", "fis", "adobe", "salesforce", "accenture", "qualys",
    }  # fmt: skip
    assert by_type["greenhouse"] == {"pubmatic", "druva"}
    assert by_type["lever"] == {"mindtickle"}
    assert by_type["jibe"] == {"zs", "avalara"}
    search = {cid for cid, c in companies.items() if getattr(c.source, "mode", None) == "search"}
    assert search == {"citi", "barclays", "deutsche-bank", "accenture", "salesforce", "adobe", "fiserv"}
    assert companies["cohesity"].enabled  # Workday site confirmed in M5: Cohesity_Careers


def test_cli_validate_config_ok(capsys) -> None:
    assert main(["--config-dir", str(CONFIG_DIR), "validate-config"]) == 0
    assert "sources.yaml  OK  48 companies" in capsys.readouterr().out


def test_cli_validate_config_reports_errors(config_dir: Path, capsys) -> None:
    mutate(config_dir, "rules.yaml", lambda d: d["bands"].update(strong=50))
    assert main(["--config-dir", str(config_dir), "validate-config"]) == 1
    err = capsys.readouterr().err
    assert "Config invalid" in err
    assert "rules.yaml: bands: bands must satisfy strong > good > review" in err
