from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import csv_to_companies as gen
from tests.unit.config.conftest import CONFIG_DIR
from veyra.config import load_config


@pytest.fixture(scope="module")
def companies() -> dict[str, dict]:
    return {c["id"]: c for c in gen.build_companies()}


def test_every_csv_row_becomes_a_company(companies: dict[str, dict]) -> None:
    assert len(companies) == 48


def test_only_v1_rows_get_adapters(companies: dict[str, dict]) -> None:
    kinds: dict[str, int] = {}
    for c in companies.values():
        kinds[c["source"]["type"]] = kinds.get(c["source"]["type"], 0) + 1
    assert kinds == {"workday": 16, "greenhouse": 2, "lever": 1, "jibe": 2, "none": 27}
    # V1.5 candidates stay watchlist-only
    for cid in ("siemens", "john-deere", "vois", "icertis", "oracle", "sap", "microsoft"):
        assert companies[cid]["source"] == {"type": "none"}


def test_spec_examples(companies: dict[str, dict]) -> None:
    """The four example entries in HANDOFF §3.3."""
    redhat = companies["redhat"]
    assert redhat["source"] == {
        "type": "workday", "host": "redhat.wd5.myworkdayjobs.com", "tenant": "redhat", "site": "jobs", "mode": "full",
    }  # fmt: skip
    assert {"red hat", "redhat", "red hat india"} <= set(redhat["aliases"])
    assert (redhat["category"], redhat["boost"]) == ("product", 1)

    citi = companies["citi"]
    assert citi["source"]["site"] == "2"
    assert citi["source"]["mode"] == "search"
    assert citi["source"]["search_texts"] == gen.SEARCH_TEXTS
    assert (citi["category"], citi["boost"]) == ("bfsi_gcc", 2)

    assert companies["pubmatic"]["source"] == {"type": "greenhouse", "board": "pubmatic"}
    assert companies["pubmatic"]["boost"] == 1
    assert companies["cybage"]["source"] == {"type": "none"}
    assert (companies["cybage"]["category"], companies["cybage"]["boost"]) == ("product_engineering", 0)


def test_jibe_lever_and_confirmed_cohesity_site(companies: dict[str, dict]) -> None:
    assert companies["zs"]["source"] == {"type": "jibe", "base": "https://jobs.zs.com"}
    assert companies["avalara"]["source"] == {"type": "jibe", "base": "https://careers.avalara.com"}
    assert companies["mindtickle"]["source"] == {"type": "lever", "site": "mindtickle"}
    assert companies["cohesity"]["source"]["site"] == "Cohesity_Careers"  # confirmed live in M5
    assert companies["cohesity"]["enabled"] is True


def test_slugify() -> None:
    assert gen.slugify("Deutsche Bank") == "deutsche-bank"
    assert gen.slugify("Broadcom (VMware)") == "broadcom"
    assert gen.slugify("Dassault Systèmes") == "dassault-systemes"
    assert gen.slugify("VOIS (Vodafone Intelligent Solutions)") == "vois"


def test_unmapped_category_fails_loudly() -> None:
    with pytest.raises(ValueError, match="unmapped category"):
        gen.category_for("Space Mining")


def test_generated_block_validates(tmp_path: Path) -> None:
    dest = tmp_path / "config"
    shutil.copytree(CONFIG_DIR, dest)
    gen.write_into(dest / "sources.yaml", gen.render(gen.build_companies()))
    cfg = load_config(dest)
    assert len(cfg.sources.companies) == 48
    assert cfg.sources.sources.workday.page_size == 20  # header above `companies:` preserved
