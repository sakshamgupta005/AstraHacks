from __future__ import annotations

from datetime import UTC, datetime

import pytest

from bg.common.config import load_params, load_sim_config
from bg.sim.policies.baseline import BaselinePolicy
from bg.sim.world import World

START = datetime(2026, 5, 15, 2, 30, tzinfo=UTC)  # 08:00 IST, mid-May (hot)


@pytest.fixture(scope="session")
def params():
    return load_params()


@pytest.fixture(scope="session")
def sim_cfg():
    return load_sim_config()


@pytest.fixture
def small_world(sim_cfg, params) -> World:
    """2,000 batteries, ~740 drivers, ~12 stations; fast enough for unit tests."""
    return World(sim_cfg, params, BaselinePolicy(params), START, n_batteries=2000, seed=7)
