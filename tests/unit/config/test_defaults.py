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
    assert len(cfg.sources.companies) == 64


def test_default_companies_match_v1_source_assignments() -> None:
    """HANDOFF §3.3: Workday ×16, Greenhouse ×2, Lever ×1, Jibe ×2, everything else `none`.
    Startups found later by tools/discover_startups.py are checked separately below."""
    all_companies = load_config(CONFIG_DIR).sources.companies
    companies = {c.id: c for c in all_companies if c.category != "startup"}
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
    startups = [c for c in all_companies if c.category == "startup"]
    assert startups and all(c.source.type in ("ashby", "greenhouse", "lever") for c in startups)


def test_cli_validate_config_ok(capsys, tmp_path: Path) -> None:
    assert main(["--config-dir", str(CONFIG_DIR), "validate-config", "--data-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "sources.yaml  OK  64 companies" in out and "applications.yaml OK  0 entries" in out


def test_cli_validate_config_checks_data_files(capsys, tmp_path: Path) -> None:
    # the hand-edit mistake that happened: the empty-list placeholder left above the first entry
    (tmp_path / "applications.yaml").write_text(
        "[]\n\n- {job: vy_44f337a21f, status: applied, date: 2026-10-04}\n", encoding="utf-8"
    )
    (tmp_path / "missed.yaml").write_text(
        "- {url: https://x.example/1, date: 2026-13-01}\n", encoding="utf-8"
    )
    assert main(["--config-dir", str(CONFIG_DIR), "validate-config", "--data-dir", str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "applications.yaml line 3: not valid YAML" in err
    assert "missed.yaml: month must be in 1..12 (dates are YYYY-MM-DD)" in err


def test_cli_validate_config_reports_errors(config_dir: Path, capsys) -> None:
    mutate(config_dir, "rules.yaml", lambda d: d["bands"].update(strong=50))
    assert main(["--config-dir", str(config_dir), "validate-config"]) == 1
    err = capsys.readouterr().err
    assert "Config invalid" in err
    assert "rules.yaml: bands: bands must satisfy strong > good > review" in err
