"""Ledger engine: telemetry samples -> intervals -> attributed wear, per battery.

Feed it time slices of telemetry (each battery at most once per slice, slices in time
order) plus handouts from the swap log. Every pair of consecutive samples of a battery
becomes one interval, bucketed by the state at its start, priced by the estimator and
split by `attribution.attribute`.

Observable inputs only: telemetry (SoC, temperature, state, station, vehicle odometer,
BMS SoH), the swap log (who got which pack), driver segment, pack commissioning date,
and the public weather feed. Never the simulator, its truth, or its per-driver/per-shop
behaviour parameters.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from bg.common.config import Params
from bg.common.schemas import BatteryState
from bg.ledger.attribution import (
    BUCKET_CHARGER,
    BUCKET_ROAD,
    BUCKET_SHELF,
    Intervals,
    ReferenceParams,
    attribute,
)
from bg.ledger.estimator import EstimatorParams

STATE_INDEX = {s.value: i for i, s in enumerate(BatteryState)}
_ON_VEHICLE = STATE_INDEX["ON_VEHICLE"]
_CHARGING = STATE_INDEX["CHARGING"]
# state index -> bucket (same order as BatteryState)
_STATE_BUCKET = np.array(
    [BUCKET_ROAD, BUCKET_SHELF, BUCKET_CHARGER, BUCKET_SHELF, BUCKET_SHELF, BUCKET_SHELF]
)
_SHELF_STATES = np.array([False, True, False, True, False, False])  # ON_SHELF, COOLING
MAX_ROAD_KMH = 60.0  # odometer deltas faster than this are a vehicle change, not driving


@dataclass
class IntervalBatch:
    battery: np.ndarray  # battery index
    t0: np.ndarray
    t1: np.ndarray
    bucket: np.ndarray
    station: np.ndarray  # station index at the interval start, -1 if none
    driver: np.ndarray  # driver index holding the pack at the start, -1 if unknown
    km: np.ndarray
    ambient_c: np.ndarray
    soh: np.ndarray
    total: np.ndarray
    unavoidable: np.ndarray
    parts: np.ndarray  # (n, number of reason codes)

    @property
    def n(self) -> int:
        return self.battery.shape[0]


class Interner:
    """String id <-> dense int index."""

    def __init__(self, ids: Sequence[str] = ()):
        self.ids: list[str] = []
        self.index: dict[str, int] = {}
        for i in ids:
            self.get(i)

    def get(self, key: str | None) -> int:
        if key is None:
            return -1
        i = self.index.get(key)
        if i is None:
            i = self.index[key] = len(self.ids)
            self.ids.append(key)
        return i

    def many(self, keys: Sequence[str | None]) -> np.ndarray:
        get = self.get
        return np.fromiter((get(k) for k in keys), dtype=np.int64, count=len(keys))


class LedgerEngine:
    def __init__(
        self,
        params: Params,
        ambient_at: Callable[[np.ndarray], np.ndarray],
        battery_ids: Sequence[str],
        commissioned_epoch: np.ndarray,
        driver_segment: dict[str, str],
        station_ids: Sequence[str] = (),
    ):
        self.ep = EstimatorParams.from_params(params)
        self.rp = ReferenceParams.from_params(params)
        self.ambient_at = ambient_at
        self.v_nom = float(params("ledger.reference.pack_nominal_v"))
        self.eff = float(params("ledger.reference.charge_efficiency"))
        self.max_gap = float(params("ledger.estimator.max_gap_s"))
        self.batteries = Interner(battery_ids)
        self.stations = Interner(station_ids)
        self.drivers = Interner()
        n = len(self.batteries.ids)
        self.commissioned = np.asarray(commissioned_epoch, dtype=float)
        self.segment_wh_per_km = {
            seg: float(params(f"ledger.reference.wh_per_km_{seg}"))
            for seg in ("E_RICKSHAW", "DELIVERY_2W")
        }
        self._driver_segment = driver_segment
        self._rated: list[float] = []  # rated Wh/km per driver index
        self.driver_rated = np.zeros(0)
        for d in driver_segment:  # stable driver indices: registry order
            self._driver_index(d)

        nan = np.full(n, np.nan)
        self.prev_ts = nan.copy()
        self.prev_soc = nan.copy()
        self.prev_temp = nan.copy()
        self.prev_state = np.full(n, -1, dtype=np.int64)
        self.prev_station = np.full(n, -1, dtype=np.int64)
        self.prev_odo = nan.copy()
        self.prev_soh = nan.copy()
        self.full_since = nan.copy()
        self.off_charger = nan.copy()  # ts it last came off a charger
        # Holder history, two deep: (cur since t_cur), (prev since t_prev)
        self.h_cur = np.full(n, -1, dtype=np.int64)
        self.h_prev = np.full(n, -1, dtype=np.int64)
        self.h_cur_t = np.full(n, np.inf)
        self.h_prev_t = np.full(n, np.inf)
        self.gaps_skipped = 0

    # ------------------------------------------------------------------ events

    def on_handouts(self, battery_ids: Sequence[str], driver_ids: Sequence[str], ts: np.ndarray):
        """Swap log: pack `battery_out_id` handed to `driver_id` at `ts`. Apply in ts order."""
        order = np.argsort(ts, kind="stable")
        for k in order:
            b = self.batteries.index.get(battery_ids[k])
            if b is None:
                continue
            d = self._driver_index(driver_ids[k])
            t = float(ts[k])
            if t >= self.h_cur_t[b] or self.h_cur[b] < 0:
                self.h_prev[b], self.h_prev_t[b] = self.h_cur[b], self.h_cur_t[b]
                self.h_cur[b], self.h_cur_t[b] = d, t

    def _driver_index(self, driver_id: str) -> int:
        d = self.drivers.get(driver_id)
        if d >= len(self._rated):
            seg = self._driver_segment.get(driver_id, "E_RICKSHAW")
            self._rated.append(self.segment_wh_per_km[seg])
        return d

    def holder_at(self, b: np.ndarray, t: np.ndarray) -> np.ndarray:
        cur = np.where(t >= self.h_cur_t[b], self.h_cur[b], -1)
        prev = np.where(t >= self.h_prev_t[b], self.h_prev[b], -1)
        return np.where(cur >= 0, cur, prev)

    # ------------------------------------------------------------------ telemetry

    def process(
        self,
        b: np.ndarray,
        ts: np.ndarray,
        soc: np.ndarray,
        temp: np.ndarray,
        state: np.ndarray,
        station: np.ndarray,
        odo: np.ndarray,
        soh: np.ndarray,
        cap_ah: float,
        emit_from: float = -np.inf,
    ) -> IntervalBatch:
        """One time slice (each battery at most once). Returns the closed intervals.

        `station` is a station index (-1 if none), `odo` NaN when not on a vehicle.
        Intervals ending before `emit_from` update state but are not returned.
        """
        p_ts = self.prev_ts[b]
        dt = ts - p_ts
        has = ~np.isnan(p_ts)
        gap = has & ((dt <= 0) | (dt > self.max_gap))
        self.gaps_skipped += int(gap.sum())
        ok = has & ~gap & (ts >= emit_from)
        out = self._intervals(b[ok], ts[ok], soc[ok], temp[ok], state[ok], odo[ok], cap_ah)

        # Update per-battery state (the "sitting full" and "off the charger" clocks first).
        left = (self.prev_state[b] == _CHARGING) & (state != _CHARGING)
        self.off_charger[b[left]] = ts[left]
        full_now = _SHELF_STATES[state] & (soc >= self.rp.full_soc)
        start_clock = full_now & np.isnan(self.full_since[b])
        self.full_since[b[start_clock]] = ts[start_clock]
        self.full_since[b[~full_now]] = np.nan
        self.prev_ts[b] = ts
        self.prev_soc[b] = soc
        self.prev_temp[b] = temp
        self.prev_state[b] = state
        self.prev_station[b] = station
        self.prev_odo[b] = odo
        self.prev_soh[b] = soh
        return out

    def _intervals(self, b, ts, soc, temp, state, odo, cap_ah) -> IntervalBatch:
        t0 = self.prev_ts[b]
        s0, s1 = self.prev_soc[b], soc
        bucket = _STATE_BUCKET[self.prev_state[b]]
        dt = ts - t0
        mid = (t0 + ts) / 2.0

        road = bucket == BUCKET_ROAD
        chg = bucket == BUCKET_CHARGER
        ah = np.zeros(b.shape[0])
        ah[road] = np.maximum(0.0, s0[road] - s1[road]) / 100.0 * cap_ah
        ah[chg] = np.maximum(0.0, s1[chg] - s0[chg]) / 100.0 * cap_ah / self.eff

        driver = self.holder_at(b, t0)
        if self.driver_rated.shape[0] != len(self._rated):
            self.driver_rated = np.asarray(self._rated)
        rated = np.full(b.shape[0], self.segment_wh_per_km["E_RICKSHAW"])
        known = driver >= 0
        rated[known] = self.driver_rated[driver[known]]
        wh = ah * self.v_nom
        km_odo = odo - self.prev_odo[b]
        odo_ok = (
            road
            & (state == _ON_VEHICLE)
            & ~np.isnan(km_odo)
            & (km_odo >= 0)
            & (km_odo <= MAX_ROAD_KMH * dt / 3600.0)
        )
        km = np.where(road, np.where(odo_ok, np.nan_to_num(km_odo), wh / rated), 0.0)
        load = np.where(odo_ok & (km > 0.01), wh / np.maximum(km, 1e-9) / rated, 1.0)

        off = mid - self.off_charger[b]
        off = np.where(np.isnan(off), np.inf, off)
        full_for = np.where(
            np.isnan(self.full_since[b]), 0.0, np.nan_to_num(mid - self.full_since[b])
        )
        ambient = self.ambient_at(mid)
        iv = Intervals(
            bucket=bucket,
            dt_s=dt,
            temp_c=(self.prev_temp[b] + temp) / 2.0,
            soc0=s0,
            soc1=s1,
            ah=ah,
            load_ratio=load,
            ambient_c=ambient,
            full_for_s=full_for,
            off_charger_s=off,
            age_days=(mid - self.commissioned[b]) / 86400.0,
        )
        att = attribute(iv, self.ep, self.rp, cap_ah)
        return IntervalBatch(
            battery=b,
            t0=t0,
            t1=ts,
            bucket=bucket,
            station=self.prev_station[b],
            driver=np.where(road, driver, -1),
            km=km,
            ambient_c=ambient,
            soh=self.prev_soh[b],
            total=att.total,
            unavoidable=att.unavoidable,
            parts=att.parts,
        )


def telemetry_columns(engine: LedgerEngine, recs: Sequence[dict]) -> dict[str, np.ndarray]:
    """BatteryTelemetry dicts (stream or DB rows) -> engine.process() keyword arrays.

    Unknown batteries are dropped. `ts` may be a datetime or epoch seconds.
    """
    bidx = engine.batteries.index
    keep = [r for r in recs if r["battery_id"] in bidx]
    n = len(keep)
    to_epoch = _to_epoch
    return {
        "b": np.fromiter((bidx[r["battery_id"]] for r in keep), np.int64, n),
        "ts": np.fromiter((to_epoch(r["ts"]) for r in keep), float, n),
        "soc": np.fromiter((r["soc_pct"] for r in keep), float, n),
        "temp": np.fromiter((r["temp_c"] for r in keep), float, n),
        "state": np.fromiter((STATE_INDEX[r["state"]] for r in keep), np.int64, n),
        "station": engine.stations.many([r["station_id"] for r in keep]),
        "odo": np.fromiter(
            (np.nan if r.get("odometer_km") is None else r["odometer_km"] for r in keep), float, n
        ),
        "soh": np.fromiter((r["bms_soh_pct"] for r in keep), float, n),
    }


def _to_epoch(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        v = datetime.fromisoformat(v.replace("Z", "+00:00"))
    return v.timestamp()
