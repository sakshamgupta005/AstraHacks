"""World v3: traffic pattern and real station sites (skipped where the user-supplied inputs
in data/external/ are absent, e.g. a fresh clone)."""

from __future__ import annotations

import copy
from datetime import UTC, datetime

import pytest

from bg.common.config import load_params, load_sim_config, project_root
from bg.sim.v3.traffic import Traffic
from bg.sim.v3.world import CLEAN, TRAFFIC

need = pytest.mark.skipif(
    not (project_root() / TRAFFIC).exists() or not (project_root() / CLEAN).exists(),
    reason="World v3 inputs not present (data/external/)",
)


@need
def test_traffic_interpolates_and_is_day_normalised():
    t = Traffic(project_root() / TRAFFIC)
    assert t.raw(0, 2.0) == pytest.approx(1.0)  # Monday 02:00 is the fastest slot
    assert t.raw(2, 18.0) == pytest.approx(0.466)  # Wednesday 6 pm peak
    assert t.raw(2, 19.0) == pytest.approx((0.466 + 0.588) / 2)  # halfway to 20:00
    # 23:00 Sunday interpolates towards Monday 00:00
    assert t.raw(6, 23.0) == pytest.approx((0.789 + 0.928) / 2)
    hrs = [h / 4 for h in range(24, 88)]
    mean = sum(t.raw(d, h) / t.mean_day for d in range(7) for h in hrs) / (7 * len(hrs))
    assert mean == pytest.approx(1.0, abs=1e-9)


@need
def test_v3_world_uses_listed_sites_and_keeps_v2_default():
    from bg.sim.policies.baseline import BaselinePolicy
    from bg.sim.v3.world import WorldV3

    cfg, p = copy.deepcopy(load_sim_config()), load_params()  # the loader is cached
    assert cfg["world"]["version"] == "v2"  # v3 is opt-in
    cfg["world"]["n_drivers"], cfg["world"]["n_stations"] = 420, 10
    w = WorldV3(
        "delhi", cfg, p, BaselinePolicy(p), datetime(2027, 2, 1, tzinfo=UTC), 1134, 43, story=False
    )
    assert w.stations.n == 10 and w.v3_sites["kind"] == ["real"] * 10
    assert w.stations.demand_weight.sum() > 0
    assert w.cor.n > 0 and w.cor.weight.sum() == pytest.approx(1.0)
