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
        "subscriber",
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


# Session 11 (code review 1, W2): Guardian sees a whitelisted observation API, nothing else.
# Every name below was recorded from real Guardian runs (scheduler levels, nudges, brain
# flags, MPC) and checked as observable: swap records and station stock (inventory, soc,
# station, driver_batt, returned_at), telemetry (drv_lat, drv_lon), the registered station
# list and published hours (stations.*, open_h, close_h, is24, nearest_24h, tz,
# local_hour), announced closures (known_closures), the clock (now, start_ts) and constants.
# open_mask is the published schedule minus announced closures (W3), not the shops' real
# state. plug_rest_s is the shops' own resting practice: read only by the baseline logic
# that runs when Guardian hands a station back to the shop. seed: Guardian's own stream.
# loyalty is None in v2 runs (the v1 loyalty simulator is wall debt, never attached).
# station_ids / driver_ids: registration records; weather: public hourly weather; temp:
# pack temperature telemetry. ACTIONS are the app's requests to drivers (offers, bookings,
# slots, hand-offs): the world returns only the driver's answer, as the app would see it.
ACTIONS = frozenset(
    {"_book_ask", "_slot_ask", "_lookahead_ask", "_handoff", "_hold_longer", "_move_booking"}
)
WORLD_VISIBLE = ACTIONS | frozenset(
    {
        "driver_ids",
        "station_ids",
        "temp",
        "weather",
        "close_h",
        "driver_batt",
        "drv_lat",
        "drv_lon",
        "full_soc",
        "inventory",
        "is24",
        "known_closures",
        "local_hour",
        "loyalty",
        "nearest_24h",
        "now",
        "open_h",
        "open_mask",
        "plug_rest_s",
        "returned_at",
        "seed",
        "soc",
        "start_ts",
        "station",
        "stations",
        "tz",
    }
)
STATIONS_VISIBLE = frozenset({"lat", "lon", "n", "n_chargers"})
INVENTORY_VISIBLE = frozenset({"ready", "charging", "waiting", "free_chargers", "stock"})


class _Whitelist:
    """Read-only proxy: only the listed names, no writes, no private slots."""

    __slots__ = ("_o", "_ok", "_what")

    def __init__(self, o: Any, ok: frozenset, what: str) -> None:
        object.__setattr__(self, "_o", o)
        object.__setattr__(self, "_ok", ok)
        object.__setattr__(self, "_what", what)

    def __getattribute__(self, name: str) -> Any:
        ok = object.__getattribute__(self, "_ok")
        what = object.__getattribute__(self, "_what")
        if name not in ok:
            raise HiddenTruthError(f"{what}.{name} is not in Guardian's observation API")
        return getattr(object.__getattribute__(self, "_o"), name)

    def __setattr__(self, name: str, value: Any) -> None:
        raise HiddenTruthError(f"Guardian may not write {name}")


class WorldView:
    """Guardian's whole view of the world: a whitelist (W2), read-only, no raw world."""

    __slots__ = ("_w",)

    def __init__(self, world: Any) -> None:
        object.__setattr__(self, "_w", world)

    def __getattribute__(self, name: str) -> Any:
        w = object.__getattribute__(self, "_w")  # the world rebuilds these after init
        if name == "drivers":
            return _Whitelist(w.drivers, DRIVER_VISIBLE, "drivers")
        if name == "stations":
            return _Whitelist(w.stations, STATIONS_VISIBLE, "stations")
        if name == "inventory":
            return _Whitelist(w.inventory, INVENTORY_VISIBLE, "inventory")
        if name == "open_mask":
            return w.scheduled_open_mask
        if name in HIDDEN or name not in WORLD_VISIBLE:
            raise HiddenTruthError(f"world.{name} is not in Guardian's observation API")
        return getattr(w, name)

    def __setattr__(self, name: str, value: Any) -> None:
        raise HiddenTruthError(f"Guardian may not write world.{name}")


class GuardedPolicy:
    """Wraps a policy so every call gets a WorldView instead of the world."""

    def __init__(self, policy: Any, world: Any) -> None:
        self._p = policy
        self._view = WorldView(world)
        self._world = world

    def __getstate__(self) -> dict[str, Any]:  # snapshots (bg.sim.snapshot): view rebuilt
        return {"_p": self._p, "_world": self._world}

    def __setstate__(self, st: dict[str, Any]) -> None:
        self.__init__(st["_p"], st["_world"])

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._p, name)
        if not callable(attr):
            return attr
        view, world = self._view, self._world

        def call(*a: Any, **k: Any) -> Any:
            a = tuple(view if x is world else x for x in a)
            return attr(*a, **k)

        return call
