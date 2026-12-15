"""Dynamic fleet in the simulator: packs are commissioned, pulled for service and retired
while the world runs.

- `commission(world, station, k)`: k new packs appear on a station's shelf (waiting, at
  `fleet.new_pack_soc_pct`, SoH 100 % + manufacturing spread). Every per-pack array grows.
- `retire(world, b, reason)`: a shelf pack is removed at once. A pack on a vehicle is
  flagged PULL_FOR_SERVICE and pulled when the driver next returns it. A retired pack sends
  no more telemetry, stops ageing in the truth model, and is never handed out or planned.
  Its history stays.
- `move(world, b, station)`: a shelf pack is moved to another station's shelf.
- `daily(world)`: the fleet events of one simulated day, if `fleet.enabled`: new packs
  per station, and PULL_FOR_SERVICE when true SoH drops below the end-of-life threshold
  (`ledger.money.eol_soh_pct`) or on a random fault.

Every event is appended to `world.fleet_events` (ts, kind, battery_id, station_id,
reason), which the live service persists through bg.fleet.registry.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from bg.sim.world import World

# World's state codes (bg.sim.world imports this module lazily, so no cycle at import)
from bg.sim.world import S_CHARGING, S_RETIRED, S_SHELF, S_VEHICLE  # noqa: E402

FILL: dict[str, Any] = {
    "chg_charger": -1,
    "station": -1,
    "driver_of": -1,
    "returned_at": -np.inf,
    "active": True,
    "pull_flag": False,
}
TRUTH_1D = ("prior_cal", "prior_cyc", "tau", "phi_tot", "phi_ch")


def _grow(world: World, k: int, new_ids: list[str]) -> np.ndarray:
    n = world.n
    for name, v in list(vars(world).items()):
        if isinstance(v, np.ndarray) and v.ndim >= 1 and v.shape[0] == n and name != "_rng_offer":
            ext = np.full((k, *v.shape[1:]), FILL.get(name, 0), dtype=v.dtype)
            setattr(world, name, np.concatenate([v, ext]))
    t = world.truth
    for name in TRUTH_1D:
        setattr(t, name, np.concatenate([getattr(t, name), np.zeros(k)]))
    t.cal_by_bucket = np.hstack([t.cal_by_bucket, np.zeros((3, k))])
    t.cyc_by_bucket = np.hstack([t.cyc_by_bucket, np.zeros((3, k))])
    t._idx = np.arange(n + k)
    world.battery_ids.extend(new_ids)
    world.commissioned_at.extend([world.now] * k)
    world.chg_start_ts.extend([None] * k)
    world.n = n + k
    return np.arange(n, n + k)


def _log(world: World, kind: str, b: int, station: int, reason: str) -> None:
    world.fleet_events.append(
        {
            "ts": world.now,
            "kind": kind,
            "battery_id": world.battery_ids[b],
            "station_id": world.station_ids[station] if station >= 0 else None,
            "reason": reason,
        }
    )


def commission(
    world: World, station: int, k: int, new_ids: list[str] | None = None, reason: str = "new"
) -> np.ndarray:
    if new_ids is None:
        world.sim_seq += k  # the simulator's own namespace: never collides with API ids
        new_ids = [f"BATS{i:06d}" for i in range(world.sim_seq - k + 1, world.sim_seq + 1)]
    p = world.p
    new = _grow(world, k, new_ids)
    rng = world._rng_fleet
    amb = world.weather.ambient_c(world.now)
    world.state[new] = S_SHELF
    world.station[new] = station
    world.soc[new] = float(p("fleet.new_pack_soc_pct"))
    world.temp[new] = amb + world.stations.shelf_offset_c[station]
    world.report_phase[new] = rng.uniform(0, 1, k)
    world.mfg_soh_offset[new] = rng.normal(0, p("battery.manufacturing_soh_sd_pct"), k)
    world.initial_soh[new] = np.clip(100.0 + world.mfg_soh_offset[new], 0, 100)
    for b in new.tolist():
        world.inventory.waiting[station][b] = None
        _log(world, "commission", b, station, reason)
    world.counters.commissioned += k
    return new


def retire(world: World, b: int, reason: str) -> str:
    """'retired' at once from a shelf, 'flagged' if on a vehicle (pulled on return)."""
    if not world.active[b]:
        return "already retired"
    if world.state[b] == S_VEHICLE:
        world.pull_flag[b] = True
        _log(world, "flag", b, -1, reason)
        return "flagged"
    s = int(world.station[b])
    if world.state[b] == S_CHARGING:
        world._end_charging(b)
    if s >= 0:
        world.inventory.remove(s, b)
    world.state[b] = S_RETIRED
    world.active[b] = False
    world.retired_now.append(b)
    world.pull_flag[b] = False
    world.current[b] = 0.0
    _log(world, "retire", b, s, reason)
    world.counters.retired += 1  # station[b] keeps the last station for the final reading
    return "retired"


def move(world: World, b: int, station: int) -> str:
    if not world.active[b] or world.state[b] == S_VEHICLE:
        return "not on a shelf"
    s = int(world.station[b])
    if world.state[b] == S_CHARGING:
        world._end_charging(b)
    world.inventory.remove(s, b)
    world.station[b] = station
    group = world.inventory.ready if world.soc[b] >= world.full_soc else world.inventory.waiting
    group[station][b] = None
    _log(world, "move", b, station, f"from {world.station_ids[s]}")
    return "moved"


def daily(world: World) -> None:
    p = world.p
    rng = world._rng_fleet
    n_new = rng.poisson(float(p("fleet.new_packs_per_station_day")), world.stations.n)
    for s in np.nonzero(n_new)[0]:
        commission(world, int(s), int(n_new[s]))
    eol = float(p("ledger.money.eol_soh_pct"))
    live = np.nonzero(world.active & ~world.pull_flag)[0]
    true_soh = 100.0 - world.truth.total_loss[live] + world.mfg_soh_offset[live]
    fault = rng.random(live.size) < float(p("fleet.fault_rate_per_pack_day"))
    for b, worn, f in zip(live.tolist(), (true_soh < eol).tolist(), fault.tolist(), strict=True):
        if worn or f:
            retire(world, b, "PULL_FOR_SERVICE: " + ("SoH below end of life" if worn else "fault"))
