"""Shared helpers for adapter contract tests: recorded fixtures, a no-sleep HttpClient, a fixed clock."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from tests.unit.config.conftest import CONFIG_DIR
from veyra.clock import FixedClock
from veyra.config import VeyraConfig, load_config
from veyra.config.models import Company
from veyra.http import HttpClient

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
NOW = datetime(2026, 9, 24, 1, 47, tzinfo=UTC)


def recorded(kind: str, name: str) -> Any:
    return json.loads((FIXTURES / kind / f"{name}.json").read_text(encoding="utf-8"))


def company(cfg: VeyraConfig, company_id: str) -> Company:
    return next(c for c in cfg.sources.companies if c.id == company_id)


@pytest.fixture(scope="session")
def cfg() -> VeyraConfig:
    return load_config(CONFIG_DIR)


@pytest.fixture
def sleeps() -> list[float]:
    return []


@pytest.fixture
def http(cfg: VeyraConfig, sleeps: list[float]):
    with HttpClient(cfg.sources.http, sleep=sleeps.append) as client:
        yield client


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(NOW)
