"""Baseline policy: how shops work today.

- A returned pack rests `charging.baseline_rest_min` (planted bad shops: 0), then goes on
  a charger as soon as one is free, at the default C-rate.
- It charges to 100 %.
- Packs are plugged in only while the station is open (staff do it); a session already
  running at closing time finishes unattended, so evening packs sit full all night.
- The oldest full pack is handed out first (FIFO).
- If no pack is full, the driver gets the highest-SoC pack on site (a "partial" swap).
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

import numpy as np

from bg.common.config import Params
from bg.sim.policies.base import ChargeCommand, ChargingPolicy

if TYPE_CHECKING:
    from bg.sim.world import World


class BaselinePolicy(ChargingPolicy):
    name = "baseline"

    def __init__(self, params: Params):
        self.c_rate = float(params("charging.default_c_rate"))
        self.target = float(params("charging.baseline_target_soc_pct"))
        self.full_soc = float(params("charging.full_soc_pct"))

    def pick_handout(self, world: World, station: int) -> int | None:
        inv = world.inventory
        for b in inv.ready[station]:  # oldest ready first
            if world.soc[b] >= self.full_soc:
                return b
        candidates = [*inv.ready[station], *inv.charging[station], *inv.waiting[station]]
        if not candidates:
            return None
        return max(candidates, key=lambda b: world.soc[b])

    def plan_charging(self, world: World, now: datetime) -> list[ChargeCommand]:
        cmds: list[ChargeCommand] = []
        for s in np.nonzero(world.open_mask(now))[0]:  # staff plug packs in only while open
            cmds += self._plug(world, now, int(s), len(world.inventory.free_chargers[s]))
        return cmds

    def _plug(
        self, world: World, now: datetime, s: int, limit: int, candidates=None
    ) -> list[ChargeCommand]:
        """Up to `limit` waiting packs at station s (or of `candidates`, in waiting order),
        FIFO, once they have rested."""
        waiting = world.inventory.waiting[s] if candidates is None else candidates
        if not waiting or limit <= 0:
            return []
        elapsed = (now - world.start_ts).total_seconds()
        rest = world.plug_rest_s[s]
        cmds: list[ChargeCommand] = []
        for b in list(waiting)[: min(limit, len(world.inventory.free_chargers[s]))]:
            if elapsed - world.returned_at[b] < rest:
                break  # later returns have rested even less
            cmds.append(ChargeCommand(b, self.c_rate, self.target))
        return cmds
