"""Runtime guard for the hidden-truth wall.

Guardian (charging policy, forecaster, nudges) sees the world through `WorldView`: swap
records, telemetry (charge, temperature, current, position), offers and shop reports.
Bot personalities, trust, shop traits, the fraud answer key, ageing truth and story logs
raise `HiddenTruthError`.
"""

from __future__ import annotations

from typing import Any

HIDDEN = frozenset(
    {
        "truth",
        "last_wear",
        "answer_key",
        "shops",
        "trust",
        "story",
        "events",
        "cor",
        "_cor",  # World v3 corridors (behind the cor property)
        "city",
        "initial_soh",
        "mfg_soh_offset",
        "_hidden",
        "day_mult",
        "day_mult_log",
        "ripple",
        "_crn",
        "rng_v2",
        "booking",
        "slot",
        "reliab",
        "reserved",
        "pause_from",
        "pause_to",
        "lapsed",
        "late_stats",
        "life_stats",
        "ewa_A",
        "ewa_N",
        "kept_n",
        "handoff_days",
        "broken_diag",
    }
)
DRIVER_VISIBLE = frozenset({"n", "home", "segment"})  # registration records


class HiddenTruthError(AttributeError):
    pass


class _DriversView:
    __slots__ = ("_d",)

    def __init__(self, d: Any) -> None:
        object.__setattr__(self, "_d", d)

    def __getattr__(self, name: str) -> Any:
        if name not in DRIVER_VISIBLE:
            raise HiddenTruthError(f"drivers.{name} is hidden from Guardian")
        return getattr(self._d, name)


class WorldView:
    """Read-and-act proxy of the world handed to policies."""

    __slots__ = ("_w", "_drivers")

    def __init__(self, world: Any) -> None:
        object.__setattr__(self, "_w", world)
        object.__setattr__(self, "_drivers", _DriversView(world.drivers))

    def __getattr__(self, name: str) -> Any:
        if name in HIDDEN:
            raise HiddenTruthError(f"world.{name} is hidden from Guardian")
        if name == "drivers":
            return self._drivers
        return getattr(self._w, name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._w, name, value)


class GuardedPolicy:
    """Wraps a policy so every call gets a WorldView instead of the world."""

    def __init__(self, policy: Any, world: Any) -> None:
        self._p = policy
        self._view = WorldView(world)
        self._world = world

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._p, name)
        if not callable(attr):
            return attr
        view, world = self._view, self._world

        def call(*a: Any, **k: Any) -> Any:
            a = tuple(view if x is world else x for x in a)
            return attr(*a, **k)

        return call
