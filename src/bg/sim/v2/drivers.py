"""Driver bots for Simulation v2: personalities drawn from trait categories (hidden truth).

A personality is one option from each trait category (10-20 options each, weighted), so
drivers are combinations rather than one distribution. Values and their sources:
config/sources.yaml (`S(...)`). Arrays are structure-of-arrays, one entry per driver.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from bg.common.config import Params
from bg.sim.drivers import DriversStatic
from bg.sim.v2.city import City, Corridors, km_between
from bg.sim.v2.sources import S

ERICK, DELIVERY, RIDEHAIL = 0, 1, 2
SEG_NAMES = ("E_RICKSHAW", "DELIVERY_2W", "RIDEHAIL_2W")


def _pick(rng: np.random.Generator, options, weights, n: int) -> np.ndarray:
    w = np.asarray(weights, dtype=float)
    return np.asarray(options)[rng.choice(len(options), size=n, p=w / w.sum())]


# Trait categories: (options, weights). Per segment where the segments differ.
SHIFT_START = {  # local hour
    ERICK: (np.arange(5.0, 11.0, 0.5), [1, 2, 3, 5, 6, 6, 5, 4, 3, 2, 1, 1]),
    DELIVERY: (np.arange(7.0, 13.0, 0.5), [1, 2, 3, 4, 5, 5, 4, 4, 3, 3, 2, 1]),
    RIDEHAIL: (np.arange(6.0, 12.0, 0.5), [2, 3, 4, 5, 5, 4, 3, 3, 2, 2, 1, 1]),
}
SHIFT_LEN = {  # hours on duty incl. break and commute
    ERICK: (np.arange(8.0, 14.0, 0.5), [1, 1, 2, 3, 4, 5, 5, 4, 3, 2, 1, 1]),
    DELIVERY: (np.arange(9.0, 13.5, 0.5), [1, 2, 3, 4, 5, 5, 4, 3, 2]),
    RIDEHAIL: (np.arange(8.0, 12.5, 0.5), [2, 3, 4, 5, 5, 4, 3, 2, 1]),
}
BREAK_LEN = (np.array([0.25, 0.33, 0.5, 0.67, 0.75, 1.0, 1.25, 1.5]), [1, 2, 4, 3, 3, 3, 1, 1])
# threshold options 40 % down to 5 % (sources: swaps.threshold_soc_*)
THRESHOLD = (np.arange(40.0, 4.0, -2.5), [1, 1, 2, 2, 3, 4, 5, 6, 6, 6, 5, 4, 3, 2, 1])
VOT_MULT = (np.linspace(0.5, 1.6, 12), [1, 2, 3, 4, 5, 6, 6, 5, 4, 3, 2, 1])
LOAD = (np.linspace(0.85, 1.3, 10), [2, 4, 6, 7, 6, 4, 3, 2, 1, 1])


@dataclass
class DriversV2(DriversStatic):
    """v1 fields (`segment` 0 = E_RICKSHAW, 1 = two-wheeler; `home` = registered station)
    plus the v2 personality. Only `n` and `home` are visible to Guardian (guard.py)."""

    seg3: np.ndarray  # 0 e-rickshaw, 1 delivery 2W, 2 ride-hailing 2W
    packs: np.ndarray  # packs per swap (2 e-rickshaw, 1 two-wheeler)
    corridor: np.ndarray  # (n, 3): main + 2 backups
    res_lat: np.ndarray  # where the driver lives (residential area)
    res_lon: np.ndarray
    commute_km: np.ndarray  # one way, home to the main corridor
    break_at_h: np.ndarray  # hours after shift start
    break_len_h: np.ndarray
    window_pref: np.ndarray  # prefers swapping 11:00-17:00
    min_chaser: np.ndarray  # swaps early to stay above the plan minimum
    vot: np.ndarray  # INR per working minute
    rigidity: np.ndarray  # hidden nudge responsiveness (>1 = needs a bigger offer)
    detour_km: np.ndarray  # daily end-point detour

    @property
    def avg_speed_kmh(self) -> np.ndarray:
        return self.daily_km / np.maximum(self.shift_len_h - self.break_len_h, 1.0)


def _homes(city: City, cor: Corridors, main: np.ndarray, rng: np.random.Generator):
    """A residential area 1.5-6 km from the main corridor's middle, weighted to smaller
    (denser, lower-cost) areas: assumption documented in sources.yaml (trips.home_*)."""
    res = city.residential
    lo, hi = S("trips.home_min_km"), S("trips.home_max_km")
    lat = np.empty(main.size)
    lon = np.empty(main.size)
    for c in np.unique(main):
        idx = np.nonzero(main == c)[0]
        d = km_between(cor.mid_lat[c], cor.mid_lon[c], res[:, 0], res[:, 1])
        ok = np.nonzero((d >= lo) & (d <= hi))[0]
        if ok.size == 0:
            ok = np.argsort(d)[: max(1, min(20, d.size))]
        w = 1.0 / np.sqrt(np.maximum(res[ok, 2], 1e3))
        pick = ok[rng.choice(ok.size, size=idx.size, p=w / w.sum())]
        jit = rng.normal(0.0, 0.002, (idx.size, 2))
        lat[idx] = res[pick, 0] + jit[:, 0]
        lon[idx] = res[pick, 1] + jit[:, 1]
    return lat, lon


def build_drivers_v2(
    n: int,
    city: City,
    cor: Corridors,
    st_lat: np.ndarray,
    st_lon: np.ndarray,
    rng: np.random.Generator,
    p: Params,
) -> DriversV2:
    shares = np.array(
        [
            S("segments.share_erickshaw"),
            S("segments.share_delivery_2w"),
            S("segments.share_ridehail_2w"),
        ]
    )
    seg3 = rng.choice(3, size=n, p=shares / shares.sum()).astype(np.int8)
    start, length = np.empty(n), np.empty(n)
    km = np.empty(n)
    for s in (ERICK, DELIVERY, RIDEHAIL):
        m = seg3 == s
        k = int(m.sum())
        start[m] = _pick(rng, *SHIFT_START[s], k)
        length[m] = _pick(rng, *SHIFT_LEN[s], k)
        if s == ERICK:  # 37-123 km/day, most around 58-110 (sources daily_km.erickshaw_*)
            lo, hi = S("daily_km.erickshaw_low"), S("daily_km.erickshaw_high")
            mode = S("daily_km.erickshaw_typical")
            km[m] = rng.triangular(lo, mode, hi, k)
        elif s == DELIVERY:
            km[m] = rng.uniform(S("daily_km.delivery_low"), S("daily_km.delivery_high"), k)
        else:
            km[m] = rng.normal(S("daily_km.ridehail_typical"), 10.0, k)
    start = start + rng.uniform(-0.25, 0.25, n)
    brk_len = _pick(rng, *BREAK_LEN, n)
    # break in the middle third of the shift, moved out of the passenger peaks
    brk_at = length * rng.uniform(0.35, 0.65, n)
    for _ in range(3):
        h = (start + brk_at) % 24
        in_peak = ((h >= S("swaps.peak_morning_start_h")) & (h < S("swaps.peak_morning_end_h"))) | (
            (h >= S("swaps.peak_evening_start_h")) & (h < S("swaps.peak_evening_end_h"))
        )
        brk_at = np.where(in_peak, brk_at + 2.0, brk_at)
    brk_at = np.minimum(brk_at, length - brk_len - 0.5)

    thr = _pick(rng, *THRESHOLD, n) + rng.uniform(-1.0, 1.0, n)
    thr = np.clip(thr, S("swaps.threshold_soc_low"), S("swaps.threshold_soc_high"))
    two_w = seg3 != ERICK
    thr = np.where(two_w, np.minimum(thr + 10.0, S("swaps.threshold_soc_high")), thr)

    main = rng.choice(cor.n, size=n, p=cor.weight)
    # backups: corridors from the same anchor or nearby, skewed to popular ones
    backups = np.empty((n, 2), dtype=np.int64)
    d_mid = km_between(
        cor.mid_lat[:, None], cor.mid_lon[:, None], cor.mid_lat[None, :], cor.mid_lon[None, :]
    )
    near = np.argsort(d_mid, axis=1)[:, 1:9]
    for c in np.unique(main):
        idx = np.nonzero(main == c)[0]
        cand = near[c]
        w = cor.weight[cand]
        for j in range(2):
            backups[idx, j] = cand[rng.choice(cand.size, size=idx.size, p=w / w.sum())]
    corridor = np.column_stack([main, backups]).astype(np.int32)

    res_lat, res_lon = _homes(city, cor, main, rng)
    commute = km_between(res_lat, res_lon, cor.mid_lat[main], cor.mid_lon[main]) * S(
        "choice.circuity"
    )
    km = np.maximum(km, 2.0 * commute + 20.0)  # daily km includes the commute

    # registered (habitual) station: nearest to the main corridor's middle
    d_st = km_between(
        cor.mid_lat[main][:, None], cor.mid_lon[main][:, None], st_lat[None, :], st_lon[None, :]
    )
    home = d_st.argmin(axis=1).astype(np.int32)

    vot = S("economics.value_of_time_rupees_per_min") * _pick(rng, *VOT_MULT, n)
    rig = rng.lognormal(0.0, S("choice.rigidity_sigma"), n)
    load = _pick(rng, *LOAD, n)
    seg2 = np.where(seg3 == ERICK, 0, 1).astype(np.int8)
    wh = (
        np.where(
            seg2 == 0,
            float(p("segments.E_RICKSHAW.wh_per_km")),
            float(p("segments.DELIVERY_2W.wh_per_km")),
        )
        * load
    )
    packs = np.where(
        seg3 == ERICK, int(S("swaps.packs_per_swap_erickshaw")), int(S("swaps.packs_per_swap_2w"))
    ).astype(np.int8)
    # Calibration v4 (all 0 in v2/v3, so their draws are unchanged): e-rickshaw drivers are
    # subscribers (unlimited swaps: swap earlier) or pay-per-swap (swap later), each with
    # its own threshold shift; delivery riders get their own shift. Drawn last, only in v4.
    sub_share = S("swaps.subscriber_share")
    sub = (rng.random(n) < sub_share) if sub_share > 0 else np.zeros(n, bool)
    shift = np.where(
        seg3 == ERICK,
        np.where(
            sub,
            S("swaps.threshold_shift_subscriber_pct"),
            S("swaps.threshold_shift_payperswap_pct"),
        ),
        np.where(seg3 == DELIVERY, S("swaps.threshold_shift_delivery_pct"), 0.0),
    )
    if shift.any():
        thr = np.clip(thr + shift, S("swaps.threshold_soc_low"), S("swaps.threshold_soc_high"))
    dv = DriversV2(
        segment=seg2,
        home=home,
        shift_start_h=start % 24,
        shift_len_h=length,
        daily_km=km,
        threshold_soc=thr,
        load_factor=load,
        wh_per_km=wh,
        seg3=seg3,
        packs=packs,
        corridor=corridor,
        res_lat=res_lat,
        res_lon=res_lon,
        commute_km=commute,
        break_at_h=brk_at,
        break_len_h=brk_len,
        window_pref=rng.random(n) < S("swaps.preferred_window_share"),
        min_chaser=rng.random(n) < S("subscription.min_chaser_share"),
        vot=vot,
        rigidity=rig,
        detour_km=rng.uniform(0.1, S("trips.detour_m_max") / 1000.0, n),
    )
    dv.subscriber = sub  # v4 hidden: subscriber (True) or pay-per-swap; diagnostics only
    return dv
