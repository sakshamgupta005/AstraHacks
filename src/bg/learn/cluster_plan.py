"""Joint charge and redirect proposals for a cluster of stations (offline prototype)."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite
from numbers import Integral

import numpy as np

from bg.brain.mpc.model import Knobs, Model, StationState, solve


@dataclass(frozen=True, slots=True)
class ClusterStation:
    station: int
    stock: StationState  # full_now is stock available after existing reservations
    demand: tuple[float, ...]  # ordinary forecast in packs per slot, including potential redirects
    local_service_floor: tuple[int, ...]  # packs per slot to cover if nobody redirects
    hold_rupees_per_pack_slot: float
    open_slots: tuple[bool, ...] | None = None
    charger_capacity: tuple[int, ...] | None = None  # posted capacity by slot


@dataclass(frozen=True, slots=True)
class RedirectCandidate:
    """A caller-eligible offer and its estimated arrivals with and without the offer."""

    driver: int
    origin: int
    destination: int
    source_slot: int
    packs: int
    follow_through: float  # probability the offer leads to a completed target swap
    expected_cost_rupees: float  # offer cost accounting can use a separate acceptance probability
    target_slot: int | None = None  # defaults to the source arrival slot
    offer_slot: int = 0  # future offer opportunities stay provisional

    @property
    def arrival_slot(self) -> int:
        return self.source_slot if self.target_slot is None else self.target_slot


@dataclass(frozen=True, slots=True)
class ClusterPlan:
    charge_now: dict[int, tuple[int, ...]]  # pack IDs at each station
    redirects_now: tuple[RedirectCandidate, ...]  # only decisions at slot zero are actionable
    scheduled_redirects: tuple[RedirectCandidate, ...]  # provisional, including later slots
    expected_unserved_packs: float
    modeled_cost_rupees: float  # holding, unserved pack penalty, and expected offer spend


def _check_inputs(stations: Sequence[ClusterStation], offers: Sequence[RedirectCandidate]) -> int:
    if not 3 <= len(stations) <= 8 or len({s.station for s in stations}) != len(stations):
        raise ValueError("need three to eight distinct cluster stations")
    horizon = len(stations[0].demand)
    if not horizon:
        raise ValueError("need at least one forecast slot")
    for s in stations:
        if len(s.demand) != horizon or len(s.local_service_floor) != horizon:
            raise ValueError("forecast and service floor lengths must match across the cluster")
        if any(
            not (0 <= lo <= d and isfinite(d))
            for lo, d in zip(s.local_service_floor, s.demand, strict=True)
        ):
            raise ValueError("local service floor must be non-negative and within forecast demand")
        st = s.stock
        if not (
            isinstance(st.full_now, Integral)
            and isinstance(st.chargers, Integral)
            and st.full_now >= 0
            and 0 <= len(st.finishing) <= st.chargers
        ):
            raise ValueError("invalid ready stock or charger occupancy")
        if any(not isinstance(t, Integral) or t < 0 for t in st.finishing) or any(
            not isinstance(t, Integral) or t < 1 for t in st.waiting_slots
        ):
            raise ValueError("invalid completion times for current packs")
        if len(st.waiting_ids) != len(st.waiting_slots):
            raise ValueError("each waiting pack needs a completion time")
        if not isfinite(s.hold_rupees_per_pack_slot) or s.hold_rupees_per_pack_slot < 0:
            raise ValueError("holding costs must be finite and non-negative")
        if s.open_slots is not None and len(s.open_slots) != horizon:
            raise ValueError("opening schedule must match the horizon")
        if s.charger_capacity is not None and (
            len(s.charger_capacity) != horizon
            or any(
                not isinstance(c, Integral) or not 0 <= c <= st.chargers for c in s.charger_capacity
            )
        ):
            raise ValueError(
                "charger capacity must match the horizon and stay within installed capacity"
            )

    waiting_ids = [pack for s in stations for pack in s.stock.waiting_ids]
    if len(set(waiting_ids)) != len(waiting_ids):
        raise ValueError("waiting pack IDs must be unique across the cluster")
    station_ids = {s.station for s in stations}
    trips: dict[int, tuple[int, int, int]] = {}
    for offer in offers:
        if (
            not all(
                isinstance(x, Integral)
                for x in (offer.offer_slot, offer.source_slot, offer.arrival_slot, offer.packs)
            )
            or offer.origin not in station_ids
            or offer.destination not in station_ids
            or offer.origin == offer.destination
            or not 0 <= offer.offer_slot <= min(offer.source_slot, offer.arrival_slot)
            or max(offer.source_slot, offer.arrival_slot) >= horizon
            or offer.packs < 1
        ):
            raise ValueError("offer must describe a positive in-cluster swap at a forecast slot")
        if not 0 <= offer.follow_through <= 1 or not (
            isfinite(offer.expected_cost_rupees) and offer.expected_cost_rupees >= 0
        ):
            raise ValueError("offer probabilities or costs are out of range")
        trip = (offer.origin, offer.source_slot, offer.packs)
        if trips.setdefault(offer.driver, trip) != trip:
            raise ValueError("all alternatives for a driver must refer to the same swap")
    candidate_packs: Counter[tuple[int, int]] = Counter()
    for origin, slot, packs in trips.values():
        candidate_packs[origin, slot] += packs
    if any(candidate_packs[s.station, t] > d for s in stations for t, d in enumerate(s.demand)):
        raise ValueError("the unshifted forecast must cover the candidate drivers' source demand")
    return horizon


def _charge_variables(
    model: Model, stock: StationState, free_by_slot: tuple[int, ...]
) -> dict[tuple[int, int], int]:
    horizon = len(free_by_slot)
    starts = {}
    for duration, packs in Counter(stock.waiting_slots).items():
        slots = range(horizon - duration)
        if slots:
            starts.update({(duration, t): model.var(0, packs, True) for t in slots})
            model.row({starts[duration, t]: 1.0 for t in slots}, 0, packs)
    for t, free in enumerate(free_by_slot):
        active = {
            v: 1.0 for (duration, start), v in starts.items() if start <= t < start + duration
        }
        if active:
            model.row(active, 0, free)
    return starts


def _station_constraints(
    model: Model,
    station: ClusterStation,
    starts: dict[tuple[int, int], int],
    inbound: Sequence[tuple[RedirectCandidate, int]],
    outbound: Sequence[tuple[RedirectCandidate, int]],
    stockout_rupees: float,
) -> list[int]:
    stock = station.stock
    horizon = len(station.demand)
    is_open = station.open_slots if station.open_slots is not None else (True,) * horizon
    handout = [model.var(0, np.inf if opened else 0, False, -stockout_rupees) for opened in is_open]
    ready = [model.var(0, np.inf, False, station.hold_rupees_per_pack_slot) for _ in range(horizon)]
    existing_supply = stock.full_now
    ordinary_demand = 0.0
    required_local = 0

    for t, demand in enumerate(station.demand):
        finishing = stock.finishing.count(t)
        existing_supply += finishing
        ordinary_demand += demand if is_open[t] else 0
        required_local += station.local_service_floor[t]
        new_full = {v: 1.0 for (duration, start), v in starts.items() if start + duration <= t}
        balance = {handout[t]: 1.0, ready[t]: 1.0}
        balance.update(
            {v: -1.0 for (duration, start), v in starts.items() if start + duration == t}
        )
        if t:
            balance[ready[t - 1]] = -1.0
        delivered = finishing + (stock.full_now if t == 0 else 0)
        model.row(balance, delivered, delivered)

        demand_bound = {handout[t]: 1.0}
        demand_bound.update(
            {
                v: -offer.packs * offer.follow_through
                for offer, v in inbound
                if offer.arrival_slot == t
            }
        )
        demand_bound.update(
            {
                v: offer.packs * offer.follow_through
                for offer, v in outbound
                if offer.source_slot == t
            }
        )
        model.row(demand_bound, -np.inf, demand)
        if required_local > existing_supply:
            model.row(new_full, required_local - existing_supply, np.inf)

        # An offered destination needs room for all its incoming drivers. Local demand
        # takes priority and outgoing offers do not free any of this physical headroom.
        incoming = {v: -float(offer.packs) for offer, v in inbound if offer.arrival_slot <= t}
        if incoming:
            active = model.var(0, 1, True)
            for v in incoming:
                model.row({v: 1, active: -1}, -np.inf, 0)
            model.row(
                {**new_full, **incoming, active: -float(ordinary_demand)},
                -existing_supply,
                np.inf,
            )
    return handout


def plan_cluster(
    stations: Sequence[ClusterStation],
    candidates: Sequence[RedirectCandidate],
    *,
    stockout_rupees: float,
    time_limit_s: float = 5.0,
) -> ClusterPlan | None:
    """Plan observable inventory for one horizon and return first-slot actions.

    Uses the existing station MPC's MILP solver and slots-to-full representation.
    Returned packs do not replenish this offline model. Expected demand moves with
    follow-through probability, while destination capacity covers the full possible
    inbound pack count. The caller supplies the no-redirect local service floor and
    optionally supplies posted opening hours and available chargers by slot. If a
    scheduled outage invalidates an existing charge, the caller needs a fresh snapshot.
    """
    horizon = _check_inputs(stations, candidates)
    if not (
        isfinite(stockout_rupees)
        and stockout_rupees > 0
        and isfinite(time_limit_s)
        and time_limit_s > 0
    ):
        raise ValueError("stockout penalty and solver time limit must be finite and positive")
    model = Model()
    inbound: dict[int, list[tuple[RedirectCandidate, int]]] = defaultdict(list)
    outbound: dict[int, list[tuple[RedirectCandidate, int]]] = defaultdict(list)
    by_driver: dict[int, dict[int, float]] = defaultdict(dict)
    open_by_station = {s.station: s.open_slots for s in stations}
    for offer in candidates:
        opened = open_by_station[offer.destination]
        if offer.follow_through > 0 and (opened is None or opened[offer.arrival_slot]):
            v = model.var(0, 1, True, offer.expected_cost_rupees)
            inbound[offer.destination].append((offer, v))
            outbound[offer.origin].append((offer, v))
            by_driver[offer.driver][v] = 1.0
    for options in by_driver.values():
        model.row(options, 0, 1)

    all_starts = {}
    handouts = []
    for s in stations:
        capacity = (
            s.charger_capacity if s.charger_capacity is not None else (s.stock.chargers,) * horizon
        )
        free = tuple(
            cap - sum(t < finish for finish in s.stock.finishing) for t, cap in enumerate(capacity)
        )
        if min(free) < 0 or (
            s.open_slots is not None
            and any(
                floor and not opened
                for floor, opened in zip(s.local_service_floor, s.open_slots, strict=True)
            )
        ):
            return None
        starts = _charge_variables(model, s.stock, free)
        all_starts[s.station] = starts
        handouts.extend(
            _station_constraints(
                model, s, starts, inbound[s.station], outbound[s.station], stockout_rupees
            )
        )
    solution, _ = solve(model, Knobs(horizon_slots=horizon, time_limit_s=time_limit_s))
    if solution is None:
        return None

    charge_now = {}
    for s in stations:
        selected = []
        for (duration, t), v in all_starts[s.station].items():
            if t == 0:
                ids = [
                    pack
                    for pack, slots in zip(s.stock.waiting_ids, s.stock.waiting_slots, strict=True)
                    if slots == duration
                ]
                selected.extend(ids[: int(round(solution[v]))])
        charge_now[s.station] = tuple(selected)
    redirects = tuple(
        offer for entries in inbound.values() for offer, v in entries if solution[v] > 0.5
    )
    total_demand = sum(sum(s.demand) for s in stations)
    unserved = total_demand - float(solution[handouts].sum())
    # The optimize step omits the constant stockout cost if nothing is served.
    # Restore it so reports can compare plans on the same input in rupees.
    cost = float(np.dot(model.c, solution)) + total_demand * stockout_rupees
    return ClusterPlan(
        charge_now,
        tuple(offer for offer in redirects if offer.offer_slot == 0),
        redirects,
        max(unserved, 0.0),
        max(cost, 0.0),
    )
