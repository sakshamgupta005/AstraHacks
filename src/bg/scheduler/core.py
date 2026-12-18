"""The one station planner (ADR 006). The simulator's scheduler and the API's
`/stations/{id}/plan` both call `plan_station`; there is no other planning code.

Inputs are plain numbers (station state + an hourly P50 demand profile), so the same
function runs on the simulator's arrays and on live state read from Redis.

- Slot k (hour k from now) needs ceil(P90 of cumulative demand through k) + spare packs
  full by its start (minus the JIT margin). Full packs count from now, charging packs from
  their ETA, waiting packs fill the rest, filled backwards on the station's chargers.
- Scarcity (fallback): if the P90 need by some slot exceeds the whole stock plus the returns
  it can recharge by then, or the packs that must be charged exceed `charger_saturation`
  of what the chargers can turn round, every waiting pack starts now, as the baseline would.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Hashable
from dataclasses import dataclass, field
from statistics import NormalDist

import numpy as np

from bg.common.config import Params
from bg.sim import battery_physics as phys

Z90 = 1.2816


def hours_to_full_table(params: Params, c_rate: float, target: float) -> np.ndarray:
    """Hours to charge from SoC g (0.1 % grid, 1001 points) to `target` at `c_rate`."""
    eff = float(params("charging.efficiency"))
    t_start = float(params("charging.taper_start_soc"))
    t_min = float(params("charging.taper_min_fraction"))
    grid = np.linspace(0.0, 100.0, 1001)
    rate = c_rate * 100.0 * eff * phys.taper_fraction(grid, t_start, t_min)  # %/h
    step_h = np.where(grid < target, (grid[1] - grid[0]) / rate, 0.0)
    return np.cumsum(step_h[::-1])[::-1]


def latest_starts(durs_s: list[float], deadlines: list[float], n_chargers: int) -> list[float]:
    """Latest start (epoch s) for each pack so it is full by its deadline, packs sharing
    `n_chargers` chargers. Filled backwards from the latest deadline."""
    order = sorted(range(len(durs_s)), key=lambda j: -deadlines[j])
    heap = [-float("inf")] * max(n_chargers, 1)  # max-heap: time each charger is free until
    heapq.heapify(heap)
    out = [0.0] * len(durs_s)
    for j in order:
        free = -heapq.heappop(heap)
        start = min(deadlines[j], free) - durs_s[j]
        heapq.heappush(heap, -start)
        out[j] = start
    return out


@dataclass(frozen=True)
class SchedulerConfig:
    spare: int
    margin_h: float
    saturation: float
    typical_return_soc: float
    phi: float
    phi0: float
    hours_from: np.ndarray = field(repr=False)
    service_first: bool = True  # ADR 012: only spare packs wait
    service_margin: int = 1  # cover margin, in pairs (singles where 2W dominate)
    t2_start: float = 0.0  # T2: start a spare pack when P(needed within its charge) >= this
    t2_stop: float = 0.0  # T2: pause a charging spare when that probability < this
    z: float = Z90  # Session 8 reserve dial: quantile of demand the cover holds (z-score)

    @classmethod
    def from_params(cls, params: Params) -> SchedulerConfig:
        c_rate = float(params("charging.default_c_rate"))
        target = float(params("charging.baseline_target_soc_pct"))
        return cls(
            spare=int(params("scheduler.spare_packs")),
            margin_h=float(params("scheduler.jit_margin_min")) / 60.0,
            saturation=float(params("scheduler.charger_saturation")),
            typical_return_soc=float(params("drivers.swap_threshold_soc_mean")),
            phi=float(params("forecast.dispersion_phi")),
            phi0=float(params("forecast.dispersion_phi0")),
            hours_from=hours_to_full_table(params, c_rate, target),
            service_first=bool(params("scheduler.service_first")),
            service_margin=int(params("scheduler.service_first_margin")),
            t2_start=float(params("scheduler.t2_start")),
            t2_stop=max(float(params("scheduler.t2_start")) - float(params("scheduler.t2_gap")), 0),
            z=float(NormalDist().inv_cdf(float(params("scheduler.cover_quantile")))),
        )

    def hours_to_full(self, soc: float) -> float:
        return float(self.hours_from[int(np.clip(round(soc * 10), 0, 1000))])


@dataclass(frozen=True)
class StationState:
    now_ts: float  # epoch s
    n_chargers: int
    n_ready: int
    charging_socs: list[float]
    waiting: list[tuple[Hashable, float]]  # (pack key, SoC) the plan may schedule
    n_other: int = 0  # packs on the shelf the plan does not control (count toward stock)


@dataclass
class StationPlan:
    mode: str  # "jit" | "fallback" | "idle"
    starts: list[tuple[float, Hashable]]  # (start epoch s, pack key), sorted
    need: np.ndarray  # packs needed full by each slot (P90 + spare)
    supply: np.ndarray  # full + charging packs ready by each slot
    scarce: bool  # stock- or charger-bound in the lookahead
    reason: str
    first_scarce_slot: int = -1  # first hour (0 = now) that is stock- or charger-bound


def _q(m, cfg) -> np.ndarray:
    """Demand quantile at the reserve dial (P90 by default), never below 0."""
    return np.maximum(np.ceil(m + cfg.z * np.sqrt(cfg.phi * m + cfg.phi0)), 0.0)


def p90_need(
    cum: np.ndarray, pair_share: float, cfg: SchedulerConfig, firm: np.ndarray | None = None
) -> np.ndarray:
    """Packs needed full by each slot: P90 of cumulative demand plus the spare buffer.

    Pair-aware (Simulation v2): e-rickshaws take two packs at once, so the share of packs
    that leave as pairs is counted in pairs (P90 of pair arrivals, x2) and the rest in
    singles. A pair visit needs both packs full, so the spare buffer is held in pairs too.
    With pair_share = 0 this is the single-pack formula of v1."""
    fc = 0.0 if firm is None else np.cumsum(firm)[: cum.size]  # booked: no spread
    if pair_share <= 0.0:
        return _q(cum, cfg) + cfg.spare + fc
    pairs = cum * pair_share / 2.0
    singles = cum * (1.0 - pair_share)
    need = 2.0 * _q(pairs, cfg) + 2 * cfg.spare + fc
    if pair_share < 1.0:
        need += _q(singles, cfg)
    return need


def valve_needed(n_full: int, next_hour_p50: float, pair_share: float, cfg) -> tuple[bool, str]:
    """Never-worse safety valve (ADR 011): if the full pairs (or full singles) on the shelf
    are below the P90 arrivals of the next 60 minutes plus one, charge everything now."""
    if pair_share >= 0.5:
        mu, have, unit = next_hour_p50 * pair_share / 2.0, n_full // 2, "pairs"
    else:
        mu, have, unit = next_hour_p50, n_full, "packs"
    p90 = float(_q(mu, cfg)) if mu > 0 else 0.0
    m = cfg.service_margin
    if have < p90 + m:
        return True, f"{have} full {unit} < P90 next hour {p90:.0f} + {m}"
    return False, f"{have} full {unit} >= P90 next hour {p90:.0f} + {m}"


def cover_packs(
    prof: np.ndarray,
    window_h: float,
    pair_share: float,
    cfg: SchedulerConfig,
    firm: np.ndarray | None = None,
) -> int:
    """Packs that must be full or finishing within the charge window: P90 demand over the
    window (pairs x 2 where pairs dominate, else singles) plus the service-first margin."""
    k = int(np.floor(window_h))
    mu = float(np.sum(prof[:k]) + (window_h - k) * (prof[k] if k < len(prof) else 0.0))

    def p90(m: float) -> float:
        return float(_q(m, cfg)) if m > 0 else 0.0

    fk = 0.0
    if firm is not None:  # booked arrivals: near-certain, counted without spread
        fk = float(np.sum(firm[:k]) + (window_h - k) * (firm[k] if k < len(firm) else 0.0))
    if pair_share >= 0.5:
        pairs, singles = mu * pair_share / 2.0, mu * (1.0 - pair_share)
        return int(2 * (p90(pairs) + cfg.service_margin) + p90(singles) + np.ceil(fk))
    return int(p90(mu) + cfg.service_margin + np.ceil(fk))


def must_charge_now(
    st: StationState,
    prof: np.ndarray,
    cfg: SchedulerConfig,
    pair_share: float,
    firm: np.ndarray | None = None,
) -> tuple[list[Hashable], int, int]:
    """ADR 012, only spare packs wait. Ready-soon = full packs + packs that will be full
    within the charge window W (a typical return to full) if charged now, with the
    station's chargers (packs queue for a free charger, fullest first). Waiting packs are
    put on charge now, fullest first, until ready-soon >= cover. Returns (packs, cover,
    ready-soon)."""
    W = cfg.hours_to_full(cfg.typical_return_soc) * 3600.0
    end = st.now_ts + W
    free_at = sorted(
        [st.now_ts + cfg.hours_to_full(x) * 3600.0 for x in st.charging_socs]
        + [st.now_ts] * max(st.n_chargers - len(st.charging_socs), 0)
    )[: max(st.n_chargers, 1)]
    ready = st.n_ready + sum(1 for t in free_at if st.now_ts < t <= end)
    cover = cover_packs(np.asarray(prof, float), W / 3600.0, pair_share, cfg, firm)
    out: list[Hashable] = []
    for key, soc in sorted(st.waiting, key=lambda kv: -kv[1]):
        if ready >= cover:
            break
        out.append(key)
        start = heapq.heappop(free_at) if free_at else st.now_ts
        start = max(start, st.now_ts)
        fin = start + cfg.hours_to_full(soc) * 3600.0
        heapq.heappush(free_at, fin)
        if fin <= end:
            ready += 1
    return out, cover, ready


def need_prob(prof: np.ndarray, window_h: float, rank: int, cfg: SchedulerConfig) -> float:
    """T2: probability that demand over the next `window_h` hours reaches `rank` packs
    (over-dispersed Poisson, normal approximation with a continuity correction)."""
    k = int(np.floor(window_h))
    mu = float(np.sum(prof[:k]) + (window_h - k) * (prof[k] if k < len(prof) else 0.0))
    sd = float(np.sqrt(cfg.phi * mu + cfg.phi0))
    z = (rank - 0.5 - mu) / max(sd, 1e-9)
    return float(0.5 * (1.0 - math.erf(z / math.sqrt(2.0))))


def plan_station_t2(
    st: StationState, prof: np.ndarray, cfg: SchedulerConfig, pair_share: float = 0.0
) -> StationPlan:
    """T2 (ADR 014): cover packs charge now (ADR 012, unchanged); each spare pack, fullest
    first, starts now once the chance that a driver needs it within its own charge time
    reaches `t2_start`. Spares below that wait and are looked at again next refresh."""
    now_keys, cover, ready = must_charge_now(st, prof, cfg, pair_share)
    t_now = st.now_ts - cfg.margin_h * 3600.0
    starts = [(t_now, k) for k in now_keys]
    taken = set(now_keys)
    rank = ready
    for key, soc in sorted(st.waiting, key=lambda kv: -kv[1]):
        if key in taken:
            continue
        rank += 1
        if need_prob(np.asarray(prof, float), cfg.hours_to_full(soc), rank, cfg) < cfg.t2_start:
            break  # later spares are needed even less
        starts.append((t_now, key))
    z = np.zeros(len(prof))
    mode = "baseline" if len(starts) == len(st.waiting) and now_keys else "t2"
    return StationPlan(mode, starts, z, z, False, f"cover {cover}, {len(starts)} start now")


def plan_station(
    st: StationState,
    prof: np.ndarray,
    cfg: SchedulerConfig,
    pair_share: float = 0.0,
    firm: np.ndarray | None = None,
) -> StationPlan:
    """Start times for the waiting packs of one station. `prof`: expected swaps (P50, in
    packs) in each one-hour slot from now (zero while closed); `pair_share`: share of those
    packs that go out as e-rickshaw pairs (learned from the swap records).

    Service first (ADR 012): the packs needed to cover P90 demand over the next charge
    window charge now, exactly as baseline would; only the packs beyond that cover are
    planned just in time. With no spare packs the station runs like baseline."""
    if cfg.t2_start > 0 and cfg.service_first and st.waiting:
        return plan_station_t2(st, prof, cfg, pair_share)
    if not cfg.service_first or not st.waiting:
        return _plan_jit(st, prof, cfg, pair_share, firm)
    now_keys, cover, ready = must_charge_now(st, prof, cfg, pair_share, firm)
    t_now = st.now_ts - cfg.margin_h * 3600.0
    first = [(t_now, k) for k in now_keys]
    if len(now_keys) == len(st.waiting):
        z = np.zeros(len(prof))
        return StationPlan(
            "baseline",
            first,
            z,
            z,
            True,
            f"no spare packs (cover {cover}, ready soon {ready}): charge all now",
        )
    taken = set(now_keys)
    soc = dict(st.waiting)
    st2 = StationState(
        now_ts=st.now_ts,
        n_chargers=st.n_chargers,
        n_ready=st.n_ready,
        charging_socs=list(st.charging_socs) + [soc[k] for k in now_keys],
        waiting=[(k, x) for k, x in st.waiting if k not in taken],
        n_other=st.n_other,
    )
    plan = _plan_jit(st2, prof, cfg, pair_share, firm)
    plan.starts = sorted(first + plan.starts)
    if now_keys:
        plan.reason = f"{len(now_keys)} packs to cover {cover} now; " + plan.reason
    return plan


def _plan_jit(
    st: StationState,
    prof: np.ndarray,
    cfg: SchedulerConfig,
    pair_share: float = 0.0,
    firm: np.ndarray | None = None,
) -> StationPlan:
    """Just-in-time plan (attempt 1). Deadlines come from the P90 cumulative need, so the
    j-th pack is due when the P90 count reaches j: the early (P10) arrival time of that
    demand, at the start of its hour."""
    prof = np.asarray(prof, dtype=float)
    cum = np.cumsum(prof)
    need = p90_need(cum, pair_share, cfg, firm)
    t0 = st.now_ts - cfg.margin_h * 3600.0
    slot_t = t0 + 3600.0 * np.arange(need.size)
    # Supply by the END of each slot: a pack on a charger counts from its real ready time,
    # so one finishing at +40 min covers this hour's later arrivals (Day 4 review). Before,
    # supply was counted at the slot start and any one-pack gap in hour 0 forced a
    # charge-everything fallback.
    slot_end = slot_t + 3600.0
    if pair_share > 0.0:
        # Pairs (ADR 011): a pack finishing late in the hour misses the pairs arriving
        # earlier in it, so it counts from the next slot (ready by the slot's start + margin).
        slot_end = slot_t + cfg.margin_h * 3600.0
    eta = np.array([st.now_ts + cfg.hours_to_full(s) * 3600.0 for s in st.charging_socs])
    supply = st.n_ready + np.array([(eta <= t).sum() for t in slot_end])
    if pair_share >= 0.5:
        supply = supply - supply % 2  # mostly pairs: a pair is ready only when both are full
    from_waiting = np.maximum.accumulate(np.maximum(need - supply, 0)).astype(int)
    waiting = sorted(st.waiting, key=lambda kv: -kv[1])
    stock = st.n_ready + len(st.charging_socs) + len(st.waiting) + st.n_other
    # Returns from swaps at least one charge time before slot k can be full again by k.
    lag = int(np.ceil(cfg.hours_to_full(cfg.typical_return_soc)))
    if firm is not None:
        cum = cum + np.cumsum(firm)[: cum.size]
    recharged = np.r_[np.zeros(lag), cum][: cum.size]
    short = np.nonzero(need - recharged >= stock)[0]
    # Charger-bound: packs that must be charged by slot k vs what the chargers turn round.
    t_c = max(cfg.hours_to_full(cfg.typical_return_soc), 1e-6)
    hours = np.maximum(np.arange(need.size) + 1.0 - cfg.margin_h, 0.0)  # until slot end
    bound = np.nonzero(
        np.maximum(need - supply, 0) >= cfg.saturation * st.n_chargers * hours / t_c + 1
    )[0]
    scarce = bool(short.size or bound.size)
    first = int(min(np.r_[short, bound])) if scarce else -1
    if scarce and waiting:
        why = "stock-bound" if short.size else "charger-bound"
        return StationPlan(
            "fallback",
            [(t0, k) for k, _ in waiting],
            need,
            supply,
            True,
            f"{why} in {first} h: charge every pack now",
            first,
        )
    n = min(len(waiting), int(from_waiting[-1]))
    if n == 0:
        return StationPlan("idle", [], need, supply, scarce, "forecast need covered", first)
    deadlines = [float(slot_t[np.searchsorted(from_waiting, j)]) for j in range(1, n + 1)]
    if pair_share >= 0.5:  # pair-mates share the earlier deadline (both full at once)
        deadlines = [deadlines[j - j % 2] for j in range(n)]
    packs = waiting[:n]
    durs = [cfg.hours_to_full(s) * 3600.0 for _, s in packs]
    starts = latest_starts(durs, deadlines, st.n_chargers)
    out = sorted(zip(starts, (k for k, _ in packs), strict=True))
    return StationPlan("jit", out, need, supply, scarce, "just in time for forecast need", first)
