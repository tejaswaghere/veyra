"""Each HANDOFF §3.4 validation rule has at least one failing example."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.unit.config.conftest import Mutation, company, mutate
from veyra.config import ConfigError, load_config


def _set(path: str, value: Any) -> Mutation:
    """Mutation that sets a dotted path, e.g. _set("fit.role_points.primary", 30)."""
    *parents, leaf = path.split(".")

    def fn(d: dict[str, Any]) -> None:
        for p in parents:
            d = d[int(p) if p.isdigit() else p]  # digits index lists and int-keyed maps (location tiers)
        d[leaf] = value

    return fn


def _del(path: str) -> Mutation:
    *parents, leaf = path.split(".")

    def fn(d: dict[str, Any]) -> None:
        for p in parents:
            d = d[p]
        del d[leaf]

    return fn


def _company(company_id: str, fn: Mutation) -> Mutation:
    return lambda d: fn(company(d, company_id))


def _duplicate_company(d: dict[str, Any]) -> None:
    d["companies"].append(dict(company(d, "redhat")))


CASES: list[tuple[str, str, Mutation, str]] = [
    # --- unknown keys are errors (extra="forbid")
    ("unknown-top", "profile.yaml", _set("colour", "blue"), "profile.yaml: colour: unknown key"),
    ("unknown-nested", "rules.yaml", _set("fit.skills.bogus", 1), "rules.yaml: fit.skills.bogus: unknown key"),
    ("unknown-company", "sources.yaml", _company("redhat", _set("priority", "P1")),
     "sources.yaml: companies.2.priority: unknown key"),
    ("unknown-source-field", "sources.yaml", _company("pubmatic", _set("source.site", "x")),
     "companies.7.source.greenhouse.site: unknown key"),
    # --- role_points ordering
    ("primary<=adjacent", "rules.yaml", _set("fit.role_points.adjacent", 50), "primary > adjacent > backup"),
    ("adjacent<=backup", "rules.yaml", _set("fit.role_points.backup", 35), "primary > adjacent > backup"),
    ("ambiguous>with-evidence", "rules.yaml", _set("fit.role_points.ambiguous", 36),
     "ambiguous <= ambiguous_with_skill_evidence <= adjacent"),
    ("with-evidence>adjacent", "rules.yaml", _set("fit.role_points.ambiguous_with_skill_evidence", 36),
     "ambiguous <= ambiguous_with_skill_evidence <= adjacent"),
    # --- fit components sum to 100
    ("fit-sum-role", "rules.yaml", _set("fit.role_points.primary", 55), "must equal 100 (got 105)"),
    ("fit-sum-exp", "rules.yaml", _set("fit.experience_points.explicit_fresher", 20), "must equal 100 (got 97)"),
    ("fit-sum-skills", "rules.yaml", _set("fit.skills.max_points", 30), "must equal 100 (got 105)"),
    # --- bands
    ("bands-strong<=good", "rules.yaml", _set("bands.strong", 65), "strong > good > review"),
    ("bands-good<=review", "rules.yaml", _set("bands.review", 70), "strong > good > review"),
    ("bands-over-100", "rules.yaml", _set("bands.strong", 101), "bands.strong: Input should be less than or equal to 100"),
    ("bands-negative", "rules.yaml", _set("bands.review", -1), "bands.review: Input should be greater than or equal to 0"),
    # --- preference caps
    ("cap_min<-20", "rules.yaml", _set("preference.cap_min", -21), "-20 <= cap_min < 0 < cap_max <= 20"),
    ("cap_min>=0", "rules.yaml", _set("preference.cap_min", 0), "-20 <= cap_min < 0 < cap_max <= 20"),
    ("cap_max<=0", "rules.yaml", _set("preference.cap_max", 0), "-20 <= cap_min < 0 < cap_max <= 20"),
    ("cap_max>20", "rules.yaml", _set("preference.cap_max", 21), "-20 <= cap_min < 0 < cap_max <= 20"),
    # --- salary
    ("salary-mode", "profile.yaml", _set("salary.mode", "filter"), "salary.mode: Input should be 'preference'"),
    ("salary-estimated", "profile.yaml", _set("salary.use_estimated", True), "salary.use_estimated: Input should be False"),
    ("salary-strong<min", "profile.yaml", _set("salary.strong_preference", 500000),
     "strong_preference must be >= salary.minimum_preference"),
    # --- location tiers, company boost, company ids
    ("tier-bonus-increasing", "profile.yaml", _set("locations.tiers.3.bonus", 6),
     "non-increasing by tier: tier 3 bonus 6 > tier 2 bonus 5"),
    ("boost>3", "sources.yaml", _company("citi", _set("boost", 4)), "boost: Input should be less than or equal to 3"),
    ("boost<0", "sources.yaml", _company("citi", _set("boost", -1)), "boost: Input should be greater than or equal to 0"),
    ("id-not-slug", "sources.yaml", _company("redhat", _set("id", "Red Hat")), "companies.2.id: String should match pattern"),
    ("id-duplicate", "sources.yaml", _duplicate_company, "duplicate company ids: redhat"),
    # --- workday entries
    ("workday-no-host", "sources.yaml", _company("redhat", _del("source.host")), "source.workday.host: Field required"),
    ("workday-no-tenant", "sources.yaml", _company("redhat", _del("source.tenant")), "source.workday.tenant: Field required"),
    ("workday-no-site", "sources.yaml", _company("redhat", _del("source.site")), "source.workday.site: Field required"),
    ("workday-empty-site", "sources.yaml", _company("redhat", _set("source.site", "")),
     "source.workday.site: String should have at least 1 character"),
    ("search-no-texts", "sources.yaml", _company("citi", _del("source.search_texts")),
     "mode: search requires non-empty search_texts"),
    ("search-empty-texts", "sources.yaml", _company("citi", _set("source.search_texts", [" "])),
     "mode: search requires non-empty search_texts"),
    # --- every regex compiles
    ("regex-roles", "profile.yaml", _set("roles.primary", ["machine (learning"]), "invalid regex 'machine (learning'"),
    ("regex-skill-alias", "profile.yaml", _set("skills.aliases.aws", ["[aws"]), "invalid regex '[aws'"),
    ("regex-location", "profile.yaml", _set("locations.tiers.1.match", ["pune)"]), "invalid regex 'pune)'"),
    ("regex-gate", "rules.yaml", _set("gates.seniority_reject", ["\\bsenior(\\b"]), "invalid regex"),
    ("regex-ladder-key", "rules.yaml", _set("gates.level_ladders.bank.titles", {"*analyst": "entry"}),
     "invalid regex '*analyst'"),
    ("regex-markers", "rules.yaml", _set("gates.experience.required_markers", ["must("]), "invalid regex 'must('"),
    # --- secrets never appear in config
    ("secret-bot-token", "sources.yaml", _set("http.telegram_bot_token", "123:abc"),
     "http.telegram_bot_token: secret-like key"),
    ("secret-app-key", "sources.yaml", _set("sources.adzuna.app_key", "x"), "sources.adzuna.app_key: secret-like key"),
    ("secret-password", "sources.yaml", _set("sources.email_alerts.gmail_app_password", "x"),
     "gmail_app_password: secret-like key"),
    ("secret-apikey", "profile.yaml", _set("apikey", "x"), "apikey: secret-like key"),
    # --- cross-file: bank ladder must name real company ids
    ("bank-ladder-unknown-company", "rules.yaml", _set("gates.level_ladders.bank.companies", ["barclays", "jpmorgan"]),
     "unknown company ids (not in sources.yaml companies): jpmorgan"),
]  # fmt: skip


@pytest.mark.parametrize(
    ("filename", "mutation", "expected"), [c[1:] for c in CASES], ids=[c[0] for c in CASES]
)
def test_rule_rejects_bad_config(config_dir: Path, filename: str, mutation: Mutation, expected: str) -> None:
    mutate(config_dir, filename, mutation)
    with pytest.raises(ConfigError) as exc:
        load_config(config_dir)
    assert any(expected in e for e in exc.value.errors), exc.value.errors


def test_yaml_syntax_error_reports_file_and_line(config_dir: Path) -> None:
    path = config_dir / "rules.yaml"
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[4] = "  seniority_reject: [unclosed"  # line 5
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_config(config_dir)
    (err,) = exc.value.errors
    assert err.startswith("rules.yaml:line ")
    assert "YAML syntax error" in err


def test_missing_file_is_reported(config_dir: Path) -> None:
    (config_dir / "profile.yaml").unlink()
    with pytest.raises(ConfigError, match=r"profile.yaml: file not found"):
        load_config(config_dir)


def test_errors_from_all_files_are_collected(config_dir: Path) -> None:
    mutate(config_dir, "profile.yaml", _set("salary.mode", "filter"))
    mutate(config_dir, "rules.yaml", _set("bands.strong", 10))
    with pytest.raises(ConfigError) as exc:
        load_config(config_dir)
    files = {e.split(":")[0] for e in exc.value.errors}
    assert files == {"profile.yaml", "rules.yaml"}


def test_plural_tokens_keys_are_not_secrets(config_dir: Path) -> None:
    """The defaults' `*_tokens` keys are lists of title words, not credentials."""
    cfg = load_config(config_dir)
    assert cfg.rules.gates.technical_override_tokens
