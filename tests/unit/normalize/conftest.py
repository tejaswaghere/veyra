from __future__ import annotations

import pytest

from tests.unit.config.conftest import CONFIG_DIR
from veyra.config import VeyraConfig, load_config


@pytest.fixture(scope="session")
def cfg() -> VeyraConfig:
    """The shipped default config – normalisers are tested against exactly what runs in production."""
    return load_config(CONFIG_DIR)
