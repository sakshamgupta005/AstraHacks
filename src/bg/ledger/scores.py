"""The "fair referee": driver and shop scores compared like with like.

Pure numpy, shared by the proof run and the API.

Drivers (one row per driver-week):
  rate        = driver-caused avoidable wear per km
  peer group  = segment x week x ambient band x pack-SoH band (coarsened if too small)
  ratio       = rate / peer-group median            (1.0 = typical for your conditions)
  gentle_km   = km x (1 - avoidable / road wear)    (avoidable share of your wear earns nothing)
  coins       = gentle_km x rate                    (more km never lowers coins)
Shops (one row per station-week):
  x           = shop-caused avoidable wear per swap
  peer group  = zone x week (same weather)
  care        = clip(1 - slope x / reference median, 0, 1), slope 0.5: the median shop
                scores 0.5. The reference median (per zone) is FROZEN from a baseline period and
                recalibrated every `care_recalibrate_days`, so a shop's score doesn't move
                just because its neighbours got better or worse this week.
  bonus       = swaps x care x rate
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from bg.common.config import Params


@dataclass(frozen=True)
class ScoreParams:
    coins_per_km: float
    rupees_per_coin: float
    shop_bonus_per_swap: float
    min_group: int
    amb_band: float
    soh_band: float
    pack_cost: float
    fade_budget: float
    care_slope: float = 0.5
    care_reference_days: float = 7.0
    care_recalibrate_days: float = 91.0

    @classmethod
    def from_params(cls, p: Params) -> ScoreParams:
        return cls(
            coins_per_km=p("scores.coins_per_gentle_km"),
            rupees_per_coin=p("scores.rupees_per_coin"),
            shop_bonus_per_swap=p("scores.shop_bonus_rupees_per_swap"),
            min_group=int(p("scores.min_peer_group")),
            amb_band=p("scores.ambient_band_c"),
            soh_band=p("scores.soh_band_pct"),
            pack_cost=p("ledger.money.pack_cost_rupees"),
            fade_budget=100.0 - p("ledger.money.eol_soh_pct"),
            care_slope=p("scores.care_slope"),
            care_reference_days=p("scores.care_reference_days"),
            care_recalibrate_days=p("scores.care_recalibrate_days"),
        )

    def rupees(self, fade_pct):
        """Fade (SoH points) -> INR: fade / fade budget x pack cost."""
        return np.asarray(fade_pct) / self.fade_budget * self.pack_cost


def peer_groups(levels: list[np.ndarray], min_group: int) -> np.ndarray:
    """Assign each row a group id, using the finest key level whose group has at least
    `min_group` members. `levels` go from finest to coarsest (each an int key array);
    the coarsest level is always accepted."""
    n = levels[0].shape[0]
    gid = np.full(n, -1, dtype=np.int64)
    offset = 0
    for li, key in enumerate(levels):
        todo = gid < 0
        if not todo.any():
            break
        uniq, inv, counts = np.unique(key[todo], return_inverse=True, return_counts=True)
        ok = (counts[inv] >= min_group) | (li == len(levels) - 1)
        idx = np.nonzero(todo)[0][ok]
        gid[idx] = inv[ok] + offset
        offset += uniq.shape[0]
    return gid


def peer_ratio(metric: np.ndarray, gid: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """metric / median(metric in its peer group). Returns (ratio, group median per row).
    A zero median is floored at 10 % of the group mean (or 1e-12) to keep ratios finite."""
    med = np.zeros(metric.shape[0])
    for g in np.unique(gid):
        m = gid == g
        vals = metric[m]
        floor = max(0.1 * float(vals.mean()), 1e-12)
        med[m] = max(float(np.median(vals)), floor)
    return metric / med, med


def driver_peer_levels(segment, week, ambient_c, soh, sp: ScoreParams) -> list[np.ndarray]:
    seg = np.asarray(segment, dtype=np.int64)
    wk = np.asarray(week, dtype=np.int64)
    amb = np.floor(np.asarray(ambient_c) / sp.amb_band).astype(np.int64)
    sohb = np.floor(np.asarray(soh) / sp.soh_band).astype(np.int64)
    base = seg * 1000 + wk
    return [
        (base * 1000 + amb) * 1000 + sohb,
        base * 1000 + amb,
        base,
    ]


@dataclass
class DriverScores:
    rate: np.ndarray  # avoidable driver wear per km (SoH points / km)
    ratio: np.ndarray  # vs peer median (the referee)
    ratio_raw: np.ndarray  # vs fleet median (no referee), for comparison only
    peer_median: np.ndarray
    gentle_km: np.ndarray
    coins: np.ndarray
    coin_rupees: np.ndarray
    saved_rupees: np.ndarray  # (peer median rate - rate) x km, in INR (negative = cost)


def score_drivers(
    km, avoidable, road_wear, segment, week, ambient_c, soh, sp: ScoreParams
) -> DriverScores:
    km = np.asarray(km, dtype=float)
    avoidable = np.asarray(avoidable, dtype=float)
    road_wear = np.asarray(road_wear, dtype=float)
    rate = avoidable / np.maximum(km, 1e-9)
    gid = peer_groups(driver_peer_levels(segment, week, ambient_c, soh, sp), sp.min_group)
    ratio, med = peer_ratio(rate, gid)
    fleet_med = max(float(np.median(rate)), 1e-12)
    gentle = km * np.clip(1.0 - avoidable / np.maximum(road_wear, 1e-12), 0.0, 1.0)
    coins = gentle * sp.coins_per_km
    return DriverScores(
        rate=rate,
        ratio=ratio,
        ratio_raw=rate / fleet_med,
        peer_median=med,
        gentle_km=gentle,
        coins=coins,
        coin_rupees=coins * sp.rupees_per_coin,
        saved_rupees=sp.rupees((med - rate) * km),
    )


@dataclass
class ShopScores:
    per_swap: np.ndarray  # shop-caused avoidable wear per swap (SoH points)
    ratio: np.ndarray
    peer_median: np.ndarray
    care: np.ndarray
    bonus_rupees: np.ndarray


def zone_reference_median(per_swap, zone) -> dict[int, float]:
    """Per-zone median of shop-caused avoidable wear per swap (floored like peer_ratio)."""
    per_swap, zone = np.asarray(per_swap, dtype=float), np.asarray(zone)
    out = {}
    for z in np.unique(zone):
        v = per_swap[zone == z]
        out[int(z)] = max(float(np.median(v)), 0.1 * float(v.mean()), 1e-12)
    return out


def score_shops(
    shop_avoidable, swaps, zone, week, sp: ScoreParams, reference: dict[int, float] | None = None
) -> ShopScores:
    """`reference`: frozen per-zone median from the baseline period. If None, it is taken
    from the rows of the earliest week (the run's baseline period)."""
    swaps = np.asarray(swaps, dtype=float)
    per_swap = np.asarray(shop_avoidable, dtype=float) / np.maximum(swaps, 1.0)
    zone = np.asarray(zone, dtype=np.int64)
    week = np.asarray(week, dtype=np.int64)
    if reference is None:
        base = week == week.min()
        reference = zone_reference_median(per_swap[base], zone[base])
    fallback = zone_reference_median(per_swap, zone)
    med = np.array([reference.get(int(z), fallback[int(z)]) for z in zone])
    ratio = per_swap / med
    care = np.clip(1.0 - sp.care_slope * ratio, 0.0, 1.0)
    return ShopScores(
        per_swap=per_swap,
        ratio=ratio,
        peer_median=med,
        care=care,
        bonus_rupees=swaps * care * sp.shop_bonus_per_swap,
    )
