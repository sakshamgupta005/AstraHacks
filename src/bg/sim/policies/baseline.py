"""Baseline policy: how shops work today.

- A returned pack goes on a charger immediately (if one is free) at the default C-rate.
- It charges to 100 %.
- The oldest full pack is handed out first (FIFO).
- If no pack is full, the driver gets the highest-SoC pack on site (a "partial" swap).
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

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
        candidates = [
            *inv.ready[station], *inv.charging[station], *inv.waiting[station]
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda b: world.soc[b])

    def plan_charging(self, world: World, now: datetime) -> list[ChargeCommand]:
        inv = world.inventory
        cmds: list[ChargeCommand] = []
        for s in range(world.stations.n):
            waiting = inv.waiting[s]
            if not waiting:
                continue
            free = len(inv.free_chargers[s])
            for b in list(waiting)[:free]:  # FIFO by return time
                cmds.append(ChargeCommand(b, self.c_rate, self.target))
        return cmds
