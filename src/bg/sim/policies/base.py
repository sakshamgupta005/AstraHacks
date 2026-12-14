"""Station charging policy interface.

A policy answers two questions for the world, every tick:
1. Which pack does a station hand to a driver? (`pick_handout`)
2. Which waiting packs start charging now, at what C-rate, up to what SoC? (`plan_charging`)

Day 3's scheduler (cool-down lock, just-in-time, safety buffer) implements this same
interface, so the simulator can compare it against the baseline on identical worlds.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bg.sim.world import World


@dataclass(frozen=True)
class ChargeCommand:
    battery: int  # battery index
    c_rate: float  # 1/h
    target_soc: float  # %


class ChargingPolicy(ABC):
    name: str = "abstract"

    @abstractmethod
    def pick_handout(self, world: World, station: int) -> int | None:
        """Battery index to hand over at `station`, or None if the station has nothing."""

    @abstractmethod
    def plan_charging(self, world: World, now: datetime) -> list[ChargeCommand]:
        """Charge commands for packs currently waiting (not charging, not ready)."""

    def pause_charging(self, world: World, now: datetime) -> list[int]:
        """Packs to take off their chargers now, before they are full (default: none)."""
        return []

    def on_swap(  # noqa: B027
        self, world: World, station: int, now: datetime, driver=None, soc_in=None, b_in=None
    ) -> None:
        """Called after every completed swap (policies may learn demand from it)."""
