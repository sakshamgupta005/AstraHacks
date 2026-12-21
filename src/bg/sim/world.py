"""The simulated world: all battery state in numpy arrays, advanced one tick at a time.

Continuous physics (driving, heat, charging, ageing) is vectorised over every battery.
Discrete events (swaps, charge start/end) are rare and handled per battery in Python.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np

from bg.common import ids
from bg.common.config import Params
from bg.common.schemas import STATE_CODES, BatteryState
from bg.common.weather import Weather
from bg.sim import battery_physics as phys
from bg.sim.aging_truth import (
    BUCKET_CHARGER,
    BUCKET_ROAD,
    BUCKET_SHELF,
    AgingParams,
    AgingTruth,
    calendar_rate,
    cycle_rates,
)
from bg.sim.drivers import SEGMENTS, DriversStatic, build_drivers, on_shift
from bg.sim.policies.base import ChargingPolicy
from bg.sim.stations import StationInventory, StationsStatic, build_stations

S_VEHICLE = STATE_CODES.index(BatteryState.ON_VEHICLE)
S_SHELF = STATE_CODES.index(BatteryState.ON_SHELF)
S_CHARGING = STATE_CODES.index(BatteryState.CHARGING)
S_COOLING = STATE_CODES.index(BatteryState.COOLING)
S_FAULT = STATE_CODES.index(BatteryState.FAULT)
S_RETIRED = STATE_CODES.index(BatteryState.RETIRED)

# state code -> ageing bucket
STATE_TO_BUCKET = np.array(
    [BUCKET_ROAD, BUCKET_SHELF, BUCKET_CHARGER, BUCKET_SHELF, BUCKET_SHELF, BUCKET_SHELF],
    dtype=np.int8,
)
STATE_NAMES = [s.value for s in STATE_CODES]


def iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat().replace("+00:00", "Z")


@dataclass
class TickEvents:
    swaps: list[dict[str, Any]] = field(default_factory=list)
    sessions: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Counters:
    swaps: int = 0
    partial_swaps: int = 0  # handed-over pack below the "full" threshold
    stranded: int = 0  # wanted to swap, no pack at home or nearest station
    blocked_by_closure: int = 0  # wanted to swap, no open station reachable -> shift ended
    after_hours_24h_swaps: int = 0  # swapped at a 24-hour station because theirs was closed
    sessions: int = 0
    peak_by_day: dict = field(default_factory=dict)  # local day -> [packs, kW] charging
    # partial-pack offer (Day 4)
    offers_made: int = 0
    offers_accepted: int = 0
    offers_declined_waited: int = 0
    offers_declined_took_best: int = 0
    offer_wait_min: float = 0.0
    offer_prorata_sum: float = 0.0
    commissioned: int = 0  # packs added at runtime (bg.sim.fleet)
    retired: int = 0  # packs pulled for service / retired at runtime
    closure_wasted_trips: int = 0  # drove to a station closed for the day (not told)
    closure_detour_min: float = 0.0  # minutes lost to those trips
    calibration_blocked: int = 0  # offers withheld: pack due its calibration full charge


class World:
    def __init__(
        self,
        sim_cfg: dict[str, Any],
        params: Params,
        policy: ChargingPolicy,
        start_ts: datetime,
        n_batteries: int | None = None,
        seed: int | None = None,
        bad_actors: dict[str, Any] | None = None,
    ):
        self.p = params
        self.policy = policy
        self.seed = int(seed if seed is not None else sim_cfg["seed"])
        self.run_key = ids.run_key(self.seed, int(start_ts.timestamp()))
        self.rng = np.random.default_rng(self.seed)
        w = sim_cfg["world"]
        n = int(n_batteries or w["n_batteries"])
        n_drv = max(1, round(n * w["drivers_per_battery"]))
        n_stn = max(2, round(n * w["stations_per_battery"]))
        if n_drv >= n:
            raise ValueError("need more batteries than drivers")

        self.tz = timedelta(hours=w["timezone_offset_hours"])
        self.bbox = w["bbox"]
        self.weather = self._make_weather(params, w)
        self.spec = phys.PackSpec.from_params(params)
        self.start_ts = start_ts
        self.now = start_ts

        self.stations: StationsStatic = self._make_stations(n_stn, params)
        self.drivers: DriversStatic = self._make_drivers(n_drv, params)
        self.n = n
        self.plug_rest_s = np.full(n_stn, float(params("charging.baseline_rest_min")) * 60.0)
        self.answer_key = self._plant_bad_actors(bad_actors)
        self._init_hours(self.seed)
        self.rng_choice = np.random.default_rng((self.seed, 9004))
        self.loyalty = None  # bg.loyalty.sim.LoyaltySim, attached by the caller if used
        self.nudges = None  # bg.loyalty.nudges.Nudges, attached by the caller if used

        # Static ids, built once (string formatting is the slow part of telemetry).
        self.battery_ids = [ids.battery_id(i) for i in range(n)]
        self.driver_ids = [ids.driver_id(i) for i in range(n_drv)]
        self.vehicle_ids = [ids.vehicle_id(i) for i in range(n_drv)]
        self.station_ids = [ids.station_id(i) for i in range(n_stn)]

        self._init_batteries()
        self.counters = Counters()

        # Charging bookkeeping, per battery
        self.chg_c_rate = np.zeros(n)
        self.chg_target = np.zeros(n)
        self.chg_charger = np.full(n, -1, dtype=np.int32)
        self.chg_start_ts: list[datetime | None] = [None] * n
        self.chg_start_soc = np.zeros(n)
        self.chg_start_temp = np.zeros(n)
        self.chg_max_temp = np.zeros(n)
        self.chg_energy = np.zeros(n)

    # ------------------------------------------------------------------ setup
    # Hooks: Simulation v2 (bg.sim.v2.world.WorldV2) replaces the city, drivers and weather.

    def _make_weather(self, params: Params, w: dict[str, Any]):
        return Weather(params, w["timezone_offset_hours"])

    def _make_stations(self, n_stn: int, params: Params) -> StationsStatic:
        return build_stations(n_stn, self.bbox, self.rng, params)

    def _make_drivers(self, n_drv: int, params: Params) -> DriversStatic:
        return build_drivers(n_drv, self.stations.demand_weight, self.rng, params)

    def _init_hours(self, seed: int) -> None:
        """Per-station opening hours; a share of stations is open 24 h (own RNG stream, so
        the rest of the world is unchanged)."""
        p, n_s = self.p, self.stations.n
        rng = np.random.default_rng((seed, 9002))
        share = float(p("stations.share_24h"))
        is24 = np.zeros(n_s, dtype=bool)
        is24[rng.choice(n_s, size=int(round(share * n_s)), replace=False)] = True
        self.open_h = np.where(is24, 0.0, float(p("stations.open_hour_local")))
        self.close_h = np.where(is24, 24.0, float(p("stations.close_hour_local")))
        self.is24 = is24
        # Nearest 24-hour station to each station (-1 if there are none).
        self.nearest_24h = np.full(n_s, -1, dtype=np.int32)
        if is24.any():
            c24 = np.nonzero(is24)[0]
            d = np.hypot(
                self.stations.lat[:, None] - self.stations.lat[c24][None, :],
                self.stations.lon[:, None] - self.stations.lon[c24][None, :],
            )
            self.nearest_24h = c24[d.argmin(axis=1)].astype(np.int32)

    def _plant_bad_actors(self, cfg: dict[str, Any] | None) -> dict[str, list[int]]:
        """Planted bad drivers and shops for the Day 2 detection test.

        Uses its own RNG stream so the rest of the world is identical with or without it.
        Returns the hidden answer key (indices); it is never written to Kafka or the DB.
        """
        if not cfg or not cfg.get("enabled"):
            return {"bad_drivers": [], "bad_stations": []}
        rng = np.random.default_rng((self.seed, 9001))
        d, s = self.drivers, self.stations
        n_bd = max(1, round(d.n * float(cfg["driver_fraction"])))
        n_bs = max(1, round(s.n * float(cfg["shop_fraction"])))
        bad_d = np.sort(rng.choice(d.n, n_bd, replace=False))
        bad_s = np.sort(rng.choice(s.n, n_bs, replace=False))
        load = float(cfg["driver_load_factor"])
        d.wh_per_km[bad_d] = d.wh_per_km[bad_d] / d.load_factor[bad_d] * load
        d.load_factor[bad_d] = load
        d.threshold_soc[bad_d] = float(cfg["driver_swap_soc_pct"])
        s.shelf_offset_c[bad_s] += float(cfg["shop_extra_shelf_offset_c"])
        self.plug_rest_s[bad_s] = 0.0  # plug returned packs in immediately, however hot
        return {"bad_drivers": bad_d.tolist(), "bad_stations": bad_s.tolist()}

    def _init_batteries(self) -> None:
        p, rng, n = self.p, self.rng, self.n
        n_drv, n_stn = self.drivers.n, self.stations.n
        amb = self.weather.ambient_c(self.start_ts)

        self.soc = np.zeros(n)
        self.temp = np.full(n, amb)
        self.current = np.zeros(n)
        self.state = np.full(n, S_SHELF, dtype=np.int8)
        self.station = np.full(n, -1, dtype=np.int32)
        self.driver_of = np.full(n, -1, dtype=np.int32)

        # Fleet age -> prior wear, so start SoH is consistent with the ageing model.
        age_days = rng.uniform(0, p("battery.max_age_days"), n)
        self.commissioned_at = [self.start_ts - timedelta(days=float(a)) for a in age_days]
        ap = AgingParams.from_params(p)
        t_prior = np.full(n, float(p("battery.prior_temp_c")))
        cell_ah = self.spec.capacity_ah / ap.cells_parallel
        prior_fec = age_days * p("battery.prior_fec_per_day")
        age_h = age_days * 24.0
        phi_tot = prior_fec * 2.0 * cell_ah  # one FEC = full discharge + full charge
        phi_ch = phi_tot / 2.0
        i_ch_prior = float(p("charging.default_c_rate")) * cell_ah
        k_ht, k_lt, _ = cycle_rates(t_prior, 50.0, i_ch_prior, ap)
        # Prior wear at assumed average history; the high-SOC low-temperature term is
        # left out of the prior (it is ~0 above 25 degC, see docs/savings.md).
        prior_cal = (
            100.0
            * calendar_rate(t_prior, np.full(n, float(p("battery.prior_soc_pct"))), ap)
            * np.sqrt(age_h)
        )
        prior_cyc = 100.0 * (k_ht * np.sqrt(phi_tot) + k_lt * np.sqrt(phi_ch))
        self.truth = AgingTruth(ap, prior_cal, prior_cyc, age_h, phi_tot, phi_ch)
        self.fec = prior_fec.copy()
        self.mfg_soh_offset = rng.normal(0, p("battery.manufacturing_soh_sd_pct"), n)
        self.initial_soh = np.clip(100.0 - prior_cal - prior_cyc + self.mfg_soh_offset, 0, 100)

        # First n_drv batteries sit on the drivers' vehicles.
        self.driver_batt = np.arange(n_drv, dtype=np.int32)
        self.driver_of[:n_drv] = np.arange(n_drv)
        self.state[:n_drv] = S_VEHICLE
        self.soc[:n_drv] = rng.uniform(40, 100, n_drv)
        home = self.drivers.home
        self.drv_lat = self.stations.lat[home] + rng.normal(0, 0.005, n_drv)
        self.drv_lon = self.stations.lon[home] + rng.normal(0, 0.005, n_drv)
        self.odo = rng.uniform(0, 30000, n_drv)  # vehicle odometers, km
        self.returned_at = np.full(n, -np.inf)  # elapsed sim-s when last returned

        # The rest are stocked at stations, roughly in proportion to local demand.
        demand = np.bincount(home, minlength=n_stn).astype(float) + 1.0
        rest = np.arange(n_drv, n)
        self.station[rest] = rng.choice(n_stn, size=rest.size, p=demand / demand.sum())
        self.soc[rest] = rng.uniform(30, 100, rest.size)
        self.temp[rest] = amb + self.stations.shelf_offset_c[self.station[rest]]

        stock = np.bincount(self.station[rest], minlength=n_stn)
        self.stations.n_chargers = np.maximum(
            2, np.round(stock * p("stations.chargers_per_pack"))
        ).astype(np.int32)
        self.stations.n_slots = np.ceil(stock * p("stations.slots_per_pack")).astype(np.int32)
        self.inventory = StationInventory(n_stn, self.stations.n_chargers)
        full = p("charging.full_soc_pct")
        for b in rest:
            s = int(self.station[b])
            group = self.inventory.ready if self.soc[b] >= full else self.inventory.waiting
            group[s][int(b)] = None

        # Telemetry phase: spreads each battery's report evenly over the interval.
        self.report_phase = np.arange(n) / n  # fraction of the reporting interval

        # Cached params used every tick
        self.deg_per_km = float(p("drivers.deg_per_km"))
        self.speed_noise = float(p("drivers.speed_noise_sd"))
        self.p_home = float(p("drivers.p_home_station"))
        self.min_gain = float(p("drivers.min_soc_gain_pct"))
        self.swap_cooldown_s = float(p("drivers.min_minutes_between_swaps")) * 60.0
        self.next_swap_ok = np.full(n_drv, -np.inf)  # elapsed sim-seconds
        self.blocked_until = np.full(n_drv, -np.inf)  # shift ended early (elapsed sim-s)
        self.full_soc = float(full)
        self.eff = float(p("charging.efficiency"))
        self.taper_start = float(p("charging.taper_start_soc"))
        self.taper_min = float(p("charging.taper_min_fraction"))
        self.extra_heat = float(p("charging.extra_heat_fraction"))
        self.bms_noise = float(p("battery.bms_soh_noise_sd_pct"))

        # Day 4: partial-pack offer and LFP calibration (cycles since the last full charge)
        from bg.scheduler.core import hours_to_full_table
        from bg.scheduler.offer import OfferParams

        self.offer = OfferParams.from_params(p)
        self._htf = hours_to_full_table(
            p, float(p("charging.default_c_rate")), float(p("charging.baseline_target_soc_pct"))
        )
        self.cycles_since_full = np.zeros(n, dtype=np.int32)
        # capacity-advisor evidence: every swap attempt and charger time per station
        self.attempts: list[
            tuple[float, int, float, int]
        ] = []  # (elapsed s, station, soc_in, 0 full/1 partial/2 stranded)
        self.chg_seconds = np.zeros(n_stn)
        self.offer_waiting = np.full(n_drv, -1, dtype=np.int32)  # station a driver waits at
        self._rng_offer = np.random.default_rng((self.seed, 9005))
        pack_wh = float(p("battery.nominal_kwh")) * 1000.0
        self._drain_pct_h = self.drivers.avg_speed_kmh * self.drivers.wh_per_km / pack_wh * 100

        # Dynamic fleet (bg.sim.fleet): retired packs keep their history, stop everything else
        self.active = np.ones(n, dtype=bool)
        self.pull_flag = np.zeros(n, dtype=bool)  # PULL_FOR_SERVICE, pulled on next return
        self.fleet_events: list[dict[str, Any]] = []
        self.sim_seq = 0  # last simulator-assigned id (BATS namespace, bg.sim.fleet)
        self.retired_now: list[int] = []  # retired since the last publish (one last reading)
        self._rng_fleet = np.random.default_rng((self.seed, 9006))
        self.fleet_on = bool(p("fleet.enabled"))
        self._fleet_day = self.now.date()

        # Station closures (twin demo): [{"station", "start", "end", "announced_at" | None}]
        self.closures: list[dict[str, Any]] = []
        self.notify = False  # Guardian sends closure notifications to habitual drivers
        self.follow_rate = 0.7  # share of notified drivers who act on it
        self.closure_detour_s = 15 * 60.0  # a wasted trip to a closed station
        self.closure_aware = np.zeros(self.drivers.n, dtype=bool)
        self.notifications: list[dict[str, Any]] = []
        self._rng_closure = np.random.default_rng((self.seed, 9301))

    # ------------------------------------------------------------------ time

    def local_hour(self, ts: datetime) -> float:
        loc = ts + self.tz
        return loc.hour + loc.minute / 60 + loc.second / 3600

    def open_mask(self, ts: datetime | None = None) -> np.ndarray:
        """Per station: open now? (`stations.*_hour_local`; 24-hour stations always.)"""
        ts = ts or self.now
        h = self.local_hour(ts)
        m = (self.open_h <= h) & (h < self.close_h)
        for c in self.closures:
            if c["start"] <= ts < c["end"]:
                m[c["station"]] = False
        return m

    def scheduled_open_mask(self, ts: datetime | None = None) -> np.ndarray:
        """What Guardian may know (Session 11, W3): published hours minus announced closures.
        Unannounced closures, closed days, hour jitter and lunch stay hidden."""
        ts = ts or self.now
        h = self.local_hour(ts)
        m = (self.open_h <= h) & (h < self.close_h)
        for c in self.known_closures(ts):
            if c["start"] <= ts:
                m[c["station"]] = False
        return m

    def known_closures(self, now: datetime) -> list[dict[str, Any]]:
        """Announced closures that have not ended (what the scheduler may plan around)."""
        return [
            c
            for c in self.closures
            if c["announced_at"] is not None and c["announced_at"] <= now < c["end"]
        ]

    def _announce(self) -> None:
        for c in self.closures:
            if c.get("sent") or c["announced_at"] is None or self.now < c["announced_at"]:
                continue
            c["sent"] = True
            if not self.notify:
                continue
            s = c["station"]
            alt = self.station_ids[int(self.stations.nearest_other[s])]
            for drv in np.nonzero(self.drivers.home == s)[0].tolist():
                follows = bool(self._rng_closure.random() < self.follow_rate)
                self.closure_aware[drv] |= follows
                self.notifications.append(
                    {
                        "driver_id": self.driver_ids[drv],
                        "ts": iso(self.now),
                        "kind": "station_closure",
                        "station_id": self.station_ids[s],
                        "closed_from": iso(c["start"]),
                        "closed_until": iso(c["end"]),
                        "suggested_station_id": alt,
                        "text": f"{self.station_ids[s]} is closed tomorrow. {alt} will have "
                        "full packs ready for you.",
                        "followed": follows,
                    }
                )

    def is_open(self, ts: datetime | None = None, station: int | None = None) -> bool:
        """One station open? With no station: are the regular (non-24 h) stations open?"""
        m = self.open_mask(ts)
        if station is not None:
            return bool(m[station])
        reg = ~self.is24
        return bool(m[reg].any()) if reg.any() else True

    def _on_duty(self) -> np.ndarray:
        """Drivers on shift who have not ended it early (blocked by closed stations)."""
        d = self.drivers
        active = on_shift(self.local_hour(self.now), d.shift_start_h, d.shift_len_h)
        return active & (self.blocked_until <= elapsed_s(self))

    def step(self, dt_s: float) -> TickEvents:
        """Advance the world by dt seconds. Returns the discrete events of this tick."""
        self.now = self.now + timedelta(seconds=dt_s)
        ev = TickEvents()
        amb = self.weather.ambient_c(self.now)
        self._drive(dt_s)
        if self.loyalty is not None:
            self.loyalty.tick(self, self.now)
        self._thermal(amb, dt_s)
        self._charge(dt_s, ev)
        d_cal, d_cyc = self.truth.step(
            self.temp,
            self.soc,
            self.current,
            STATE_TO_BUCKET[self.state],
            dt_s,
            None if self.active.all() else self.active,
        )
        self.last_wear = d_cal + d_cyc  # % SoH points this tick (evaluation only)
        self.fec += np.abs(self.current) * dt_s / 3600.0 / (2.0 * self.spec.capacity_ah)
        if self.closures:
            self._announce()
        self._swaps(ev)
        if self.fleet_on and self.now.date() != self._fleet_day:
            from bg.sim import fleet

            self._fleet_day = self.now.date()
            fleet.daily(self)
        for b in self.policy.pause_charging(self, self.now):
            ev.sessions.append(self.stop_charging(b))
        for cmd in self.policy.plan_charging(self, self.now):
            self.start_charging(cmd.battery, cmd.c_rate, cmd.target_soc)
        return ev

    # ------------------------------------------------------------------ physics

    def _drive(self, dt_s: float) -> None:
        d = self.drivers
        active = self._on_duty()
        b = self.driver_batt
        soc_b = self.soc[b]
        noise = 1.0 + self.speed_noise * self.rng.standard_normal(d.n)
        speed = np.maximum(d.avg_speed_kmh * noise, 0.0)
        km = np.where(active & (soc_b > 0), speed * dt_s / 3600.0, 0.0)
        energy_wh = km * d.wh_per_km
        volts = phys.ocv(soc_b, self.spec)
        current = energy_wh / (dt_s / 3600.0) / volts
        self.soc[b] = phys.discharge(soc_b, energy_wh, self.spec)
        self.current[b] = current
        self.odo += km

        step = km * self.deg_per_km
        self.drv_lat = np.clip(
            self.drv_lat + step * self.rng.standard_normal(d.n),
            self.bbox["lat_min"],
            self.bbox["lat_max"],
        )
        self.drv_lon = np.clip(
            self.drv_lon + step * self.rng.standard_normal(d.n),
            self.bbox["lon_min"],
            self.bbox["lon_max"],
        )

    def _thermal(self, amb: float, dt_s: float) -> None:
        at_station = self.station >= 0
        offset = self.stations.shelf_offset_c[np.where(at_station, self.station, 0)]
        env = np.where(at_station, amb + offset, amb)
        heat = phys.joule_heat_w(self.current, self.spec)
        charging = self.state == S_CHARGING
        volts = phys.ocv(self.soc, self.spec)
        heat = heat + np.where(charging, self.extra_heat * volts * np.abs(self.current), 0.0)
        self.temp = phys.relax_temperature(self.temp, env, heat, dt_s, self.spec)

    def _charge(self, dt_s: float, ev: TickEvents) -> None:
        idx = np.nonzero(self.state == S_CHARGING)[0]
        if idx.size == 0:
            return
        new_soc, cur, energy = phys.charge_step(
            self.soc[idx],
            self.chg_c_rate[idx],
            self.chg_target[idx],
            dt_s,
            self.spec,
            self.eff,
            self.taper_start,
            self.taper_min,
        )
        self.soc[idx] = new_soc
        self.current[idx] = cur
        np.add.at(self.chg_seconds, self.station[idx], dt_s)
        self.chg_energy[idx] += energy
        self.chg_max_temp[idx] = np.maximum(self.chg_max_temp[idx], self.temp[idx])
        day = int((self.now + self.tz).timestamp() // 86400)
        kw = float(np.abs(cur * phys.ocv(new_soc, self.spec)).sum()) / 1000.0
        pk = self.counters.peak_by_day.setdefault(day, [0, 0.0])
        pk[0], pk[1] = max(pk[0], int(idx.size)), max(pk[1], kw)
        done = idx[new_soc >= self.chg_target[idx] - 1e-9]
        for b in done:
            s = int(self.station[b])
            staged = self.chg_target[b] < self.full_soc - 1e-9  # charged to a staging level
            ev.sessions.append(self._end_charging(int(b)))
            if staged:
                self.inventory.waiting[s][int(b)] = None
            else:
                self.inventory.ready[s][int(b)] = None

    # ------------------------------------------------------------------ charging

    def start_charging(self, b: int, c_rate: float, target_soc: float) -> bool:
        s = int(self.station[b])
        inv = self.inventory
        if s < 0 or b not in inv.waiting[s] or not inv.free_chargers[s]:
            return False
        del inv.waiting[s][b]
        inv.charging[s][b] = None
        self.chg_charger[b] = inv.free_chargers[s].pop()
        self.state[b] = S_CHARGING
        self.chg_c_rate[b] = c_rate
        self.chg_target[b] = target_soc
        self.chg_start_ts[b] = self.now
        self.chg_start_soc[b] = self.soc[b]
        self.chg_start_temp[b] = self.temp[b]
        self.chg_max_temp[b] = self.temp[b]
        self.chg_energy[b] = 0.0
        return True

    def stop_charging(self, b: int) -> dict[str, Any]:
        """Take a pack off its charger before it is full; it goes back to waiting."""
        msg = self._end_charging(b)
        self.inventory.waiting[int(self.station[b])][b] = None
        return msg

    def _end_charging(self, b: int) -> dict[str, Any]:
        """Take a pack off its charger and return the ChargeSession message."""
        s = int(self.station[b])
        inv = self.inventory
        inv.charging[s].pop(b, None)
        inv.free_chargers[s].append(int(self.chg_charger[b]))
        start = self.chg_start_ts[b] or self.now
        hours = max((self.now - start).total_seconds() / 3600.0, 1e-9)
        energy = float(self.chg_energy[b])
        msg = {
            "schema_version": 1,
            "session_id": ids.session_id(self.run_key, self.counters.sessions),
            "battery_id": self.battery_ids[b],
            "station_id": self.station_ids[s],
            "charger_id": ids.charger_id(s, int(self.chg_charger[b])),
            "start_ts": iso(start),
            "end_ts": iso(self.now),
            "start_soc": round(float(self.chg_start_soc[b]), 2),
            "end_soc": round(float(self.soc[b]), 2),
            "start_temp_c": round(float(self.chg_start_temp[b]), 2),
            "max_temp_c": round(float(max(self.chg_max_temp[b], self.chg_start_temp[b])), 2),
            "energy_kwh": round(energy, 4),
            "avg_c_rate": round(energy / self.spec.nominal_kwh / hours, 4),
        }
        self.counters.sessions += 1
        self.chg_charger[b] = -1
        self.chg_start_ts[b] = None
        self.state[b] = S_SHELF
        self.current[b] = 0.0
        return msg

    # ------------------------------------------------------------------ swaps

    def _swaps(self, ev: TickEvents) -> None:
        d = self.drivers
        active = self._on_duty()
        elapsed = (self.now - self.start_ts).total_seconds()
        need = np.nonzero(
            active
            & (self.soc[self.driver_batt] <= d.threshold_soc)
            & (self.next_swap_ok <= elapsed)
        )[0]
        for drv in need:
            if self.loyalty is not None:
                wait = self.loyalty.defer(self, int(drv), self.now)
                if wait > 0:  # waits for a low-demand hour (off-peak loyalty bonus)
                    self.next_swap_ok[drv] = elapsed + wait
                    continue
            self.next_swap_ok[drv] = elapsed + self.swap_cooldown_s
            self._swap_one(int(drv), ev)
        if self.nudges is not None:  # "swap before the rush" offers
            soc, thr = self.soc[self.driver_batt], d.threshold_soc
            near = np.nonzero(
                active
                & (soc > thr)
                & (soc <= thr + self.nudges.np.rush_soc_margin)
                & (self.next_swap_ok <= elapsed)
            )[0]
            for drv in self.nudges.early(self, near):
                self.next_swap_ok[drv] = elapsed + self.swap_cooldown_s
                self._swap_one(int(drv), ev)

    def _swap_one(self, drv: int, ev: TickEvents) -> None:
        home = int(self.drivers.home[drv])
        other = int(self.stations.nearest_other[home])
        # own stream: the number of swap attempts differs by policy, and must not shift
        # the driving noise (both policies then see the same drivers: common random numbers)
        first, second = (home, other) if self.rng_choice.random() < self.p_home else (other, home)
        if self.loyalty is not None:
            first, second = self.loyalty.route(drv, first, second)
        waited_at = int(self.offer_waiting[drv])
        if waited_at >= 0:  # back for the full pack they waited for
            first, second = waited_at, (other if waited_at == home else home)
        elif self.nudges is not None:  # "alternative station" offer
            first, second = self.nudges.alternative(self, drv, first, second)
        b_in = int(self.driver_batt[drv])
        is_open = self.open_mask()
        if self.closures and not self.closure_aware[drv]:
            closed = [c["station"] for c in self.closures if c["start"] <= self.now < c["end"]]
            if first in closed:  # drove there, found it shut: a wasted trip, then knows
                self.closure_aware[drv] = True
                self.counters.closure_wasted_trips += 1
                self.counters.closure_detour_min += self.closure_detour_s / 60.0
                self.next_swap_ok[drv] = elapsed_s(self) + self.closure_detour_s
                return
        tries = [x for x in (first, second) if is_open[x]]
        if not tries:
            alt = int(self.nearest_24h[home])
            if alt < 0:
                # No open station: the driver ends the shift (counted, never "stranded").
                self.counters.blocked_by_closure += 1
                d = self.drivers
                left = (d.shift_start_h[drv] + d.shift_len_h[drv] - self.local_hour(self.now)) % 24
                self.blocked_until[drv] = elapsed_s(self) + float(left) * 3600.0
                return
            tries = [alt]
        for s in tries:
            out = self.policy.pick_handout(self, s)
            if out is not None and self.soc[out] >= self.soc[b_in] + self.min_gain:
                break
        else:
            self.counters.stranded += 1  # no useful pack at either station
            self.attempts.append((elapsed_s(self), tries[0], float(self.soc[b_in]), 2))
            self.offer_waiting[drv] = -1
            return
        if self.offer.enabled and self.soc[out] < self.full_soc:
            got = self._partial_offer(drv, s, out, waited_at >= 0)
            if got is None:
                return  # the driver waits for a full pack
            out = got
        self.offer_waiting[drv] = -1
        if not is_open[first] and not is_open[second]:
            self.counters.after_hours_24h_swaps += 1  # swapped at a 24-hour station

        self._do_swap(drv, s, out, b_in, ev)

    def _do_swap(
        self, drv: int, s: int, out: int, b_in: int, ev: TickEvents, slot: int = 0
    ) -> None:
        """Hand pack `out` from station s to the driver, take back `b_in` (vehicle slot
        0 or 1: Simulation v2 e-rickshaws carry a pair). One swap record per pack."""
        inv = self.inventory
        if self.state[out] == S_CHARGING:
            ev.sessions.append(self._end_charging(out))
        inv.remove(s, out)
        soc_out = float(self.soc[out])
        self.cycles_since_full[out] = (
            0 if soc_out >= self.full_soc else self.cycles_since_full[out] + 1
        )

        # Returned pack -> station queue
        self.state[b_in] = S_SHELF
        self.station[b_in] = s
        self.driver_of[b_in] = -1
        self.current[b_in] = 0.0
        self.returned_at[b_in] = elapsed_s(self)
        inv.waiting[s][b_in] = None

        # Handed-over pack -> vehicle
        self.state[out] = S_VEHICLE
        self.station[out] = -1
        self.driver_of[out] = drv
        self.current[out] = 0.0
        (self.driver_batt if slot == 0 else self.driver_batt2)[drv] = out
        self.drv_lat[drv] = self.stations.lat[s]
        self.drv_lon[drv] = self.stations.lon[s]

        self.policy.on_swap(self, s, self.now, drv, float(self.soc[b_in]), b_in)
        if getattr(self, "nudger", None) is not None:
            self.nudger.on_swap(self, s, self.now, drv, float(self.soc[b_in]), b_in)
        if self.loyalty is not None:
            self.loyalty.on_swap(self, drv, s, self.now)
        if self.pull_flag[b_in]:
            from bg.sim import fleet

            fleet.retire(self, b_in, "PULL_FOR_SERVICE: pulled on return")
        self.attempts.append(
            (elapsed_s(self), s, float(self.soc[b_in]), int(soc_out < self.full_soc))
        )
        if soc_out < self.full_soc and not getattr(self, "_light_by_choice", False):
            self.counters.partial_swaps += 1  # an accepted evening pack is not a partial
        ev.swaps.append(
            {
                "schema_version": 1,
                "swap_id": ids.swap_id(self.run_key, self.counters.swaps),
                "ts": iso(self.now),
                "station_id": self.station_ids[s],
                "driver_id": self.driver_ids[drv],
                "battery_in_id": self.battery_ids[b_in],
                "soc_in": round(float(self.soc[b_in]), 2),
                "temp_in": round(float(self.temp[b_in]), 2),
                "battery_out_id": self.battery_ids[out],
                "soc_out": round(soc_out, 2),
            }
        )
        self.counters.swaps += 1

    def _accepts_offer(self, drv: int, off: dict[str, Any], p_acc: float) -> bool:
        return bool(self._rng_offer.random() < p_acc)

    def _partial_offer(self, drv: int, s: int, best: int, waited: bool) -> int | None:
        """No full pack at s: offer a >= min-SoC pack now (+ coins) or a wait for a full one.
        Returns the pack handed over, or None if the driver waits."""
        from bg.scheduler.offer import accept_prob, partial_offer, prorata_fraction

        if waited:
            return best  # already waited once: takes the best pack available
        inv = self.inventory
        packs: list[dict[str, Any]] = [
            {
                "key": b,
                "soc": float(self.soc[b]),
                "state": "CHARGING" if b in inv.charging[s] else "SHELF",
                "cycles_since_full": int(self.cycles_since_full[b]),
            }
            for b in (*inv.ready[s], *inv.charging[s], *inv.waiting[s])
        ]
        htf = self._htf

        def hours(soc: float) -> float:
            return float(htf[int(np.clip(round(soc * 10), 0, 1000))])

        off = partial_offer(packs, self.offer, hours)
        if off is None:
            if any(
                p["soc"] >= self.offer.min_soc and p["cycles_since_full"] >= self.offer.calib_k
                for p in packs
            ):
                self.counters.calibration_blocked += 1
            return best
        self.counters.offers_made += 1
        d = self.drivers
        left_h = (d.shift_start_h[drv] + d.shift_len_h[drv] - self.local_hour(self.now)) % 24
        need = float(left_h * self._drain_pct_h[drv])
        rick = SEGMENTS[int(d.segment[drv])] == SEGMENTS[0]  # E_RICKSHAW
        p_acc = accept_prob(off["soc"], float(d.threshold_soc[drv]), need, rick, self.offer)
        b_in = int(self.driver_batt[drv])
        if self._accepts_offer(drv, off, p_acc):
            self.counters.offers_accepted += 1
            self.counters.offer_prorata_sum += prorata_fraction(
                off["soc"], float(self.soc[b_in]), self.full_soc
            )
            if self.loyalty is not None:
                t = self.now.timestamp()
                self.loyalty.ledger.earn(
                    f"partial:{drv}:{t:.0f}",
                    drv,
                    t,
                    int((self.now + self.tz).timestamp() // 86400),
                    self.offer.coins,
                    "partial_pack",
                    "took a partial pack in the rush",
                )
            return int(off["key"])
        wait = off["wait_min"]
        if wait is not None and wait <= self.offer.wait_max_min:
            self.counters.offers_declined_waited += 1
            self.counters.offer_wait_min += wait
            self.offer_waiting[drv] = s
            self.next_swap_ok[drv] = elapsed_s(self) + wait * 60.0 + 1.0
            return None
        self.counters.offers_declined_took_best += 1
        return best

    # ------------------------------------------------------------------ telemetry

    def due_for_report(self, elapsed_prev_s: float, elapsed_s: float, interval_s: float):
        """Indices of batteries whose report time falls in (elapsed_prev, elapsed]."""
        phase = self.report_phase * interval_s
        k_now = np.floor((elapsed_s - phase) / interval_s)
        k_prev = np.floor((elapsed_prev_s - phase) / interval_s)
        due = np.nonzero((k_now > k_prev) & self.active)[0]
        if self.retired_now:  # one last reading (state RETIRED) so live views drop them
            due = np.union1d(due, self.retired_now)
            self.retired_now.clear()
        return due

    def bms_soh(self, idx: np.ndarray) -> np.ndarray:
        noise = self.rng.normal(0, self.bms_noise, idx.size)
        true_soh = 100.0 - self.truth.total_loss[idx] + self.mfg_soh_offset[idx]
        return np.clip(true_soh + noise, 0, 100)

    def telemetry(self, idx: np.ndarray) -> list[dict[str, Any]]:
        """BatteryTelemetry v1 dicts for the given battery indices, stamped `self.now`."""
        if idx.size == 0:
            return []
        ts = iso(self.now)
        soc = np.round(self.soc[idx], 2)
        cur = np.round(self.current[idx], 2)
        volt = np.round(phys.terminal_voltage(self.soc[idx], self.current[idx], self.spec), 2)
        temp = np.round(self.temp[idx], 2)
        soh = np.round(self.bms_soh(idx), 2)
        cyc = np.floor(self.fec[idx]).astype(np.int64)
        state = self.state[idx]
        stn = self.station[idx]
        drv = self.driver_of[idx]
        kwh = self.spec.nominal_kwh
        out = []
        for j, b in enumerate(idx.tolist()):
            st = int(state[j])
            rec = {
                "schema_version": 1,
                "battery_id": self.battery_ids[b],
                "ts": ts,
                "soc_pct": float(soc[j]),
                "voltage_v": float(volt[j]),
                "current_a": float(cur[j]),
                "temp_c": float(temp[j]),
                "bms_soh_pct": float(soh[j]),
                "cycle_count": int(cyc[j]),
                "state": STATE_NAMES[st],
                "station_id": None,
                "vehicle_id": None,
                "lat": None,
                "lon": None,
                "odometer_km": None,
                "chemistry": "LFP",
                "nominal_kwh": kwh,
            }
            if st == S_VEHICLE:
                dd = int(drv[j])
                rec["vehicle_id"] = self.vehicle_ids[dd]
                rec["lat"] = round(float(self.drv_lat[dd]), 5)
                rec["lon"] = round(float(self.drv_lon[dd]), 5)
                rec["odometer_km"] = round(float(self.odo[dd]), 3)
            else:
                rec["station_id"] = self.station_ids[int(stn[j])]
            out.append(rec)
        return out

    # ------------------------------------------------------------------ static rows

    def station_rows(self) -> list[dict[str, Any]]:
        s = self.stations
        return [
            {
                "station_id": self.station_ids[i],
                "lat": round(float(s.lat[i]), 6),
                "lon": round(float(s.lon[i]), 6),
                "zone": s.zone[i],
                "n_chargers": int(s.n_chargers[i]),
                "n_slots": int(s.n_slots[i]),
                "partner_id": ids.partner_id(i),
                "shelf_temp_offset_c": round(float(s.shelf_offset_c[i]), 3),
                "open_hour_local": float(self.open_h[i]),
                "close_hour_local": float(self.close_h[i]),
            }
            for i in range(s.n)
        ]

    def driver_rows(self) -> list[dict[str, Any]]:
        d = self.drivers
        return [
            {
                "driver_id": self.driver_ids[i],
                "segment": SEGMENTS[int(d.segment[i])].value,
                "home_station_id": self.station_ids[int(d.home[i])],
                "shift_start_hour": round(float(d.shift_start_h[i]), 3),
                "shift_end_hour": round(float((d.shift_start_h[i] + d.shift_len_h[i]) % 24), 3),
                "typical_daily_km": round(float(d.daily_km[i]), 2),
                "swap_threshold_soc": round(float(d.threshold_soc[i]), 2),
                "load_factor": round(float(d.load_factor[i]), 3),
            }
            for i in range(d.n)
        ]

    def battery_rows(self) -> list[dict[str, Any]]:
        return [
            {
                "battery_id": self.battery_ids[i],
                "chemistry": "LFP",
                "nominal_kwh": self.spec.nominal_kwh,
                "commissioned_at": self.commissioned_at[i],
                "initial_soh_pct": round(float(self.initial_soh[i]), 3),
            }
            for i in range(self.n)
        ]


def elapsed_s(world: World) -> float:
    return (world.now - world.start_ts).total_seconds()


def sim_start(sim_cfg: dict[str, Any], mode: str) -> datetime:
    """Realtime uses wall-clock now (rounded to the second); fast-forward a fixed date."""
    if mode == "realtime":
        return datetime.now(UTC).replace(microsecond=0)
    return datetime.fromisoformat(sim_cfg["modes"]["fast_forward"]["start"].replace("Z", "+00:00"))
