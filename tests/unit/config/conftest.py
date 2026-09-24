from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
CONFIG_DIR = REPO / "config"


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    """A private copy of the shipped default config that a test may mutate."""
    dest = tmp_path / "config"
    shutil.copytree(CONFIG_DIR, dest)
    return dest


Mutation = Callable[[dict[str, Any]], None]


def mutate(config_dir: Path, filename: str, fn: Mutation) -> None:
    path = config_dir / filename
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    fn(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def company(data: dict[str, Any], company_id: str) -> dict[str, Any]:
    return next(c for c in data["companies"] if c["id"] == company_id)
