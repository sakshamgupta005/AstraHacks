"""Simulation v2 world: driver and shop bots on an OpenStreetMap city.

Keeps v1's battery physics, ageing truth, station inventory, policies and telemetry; replaces
the city (config/cities/<name>.yaml), the drivers (personalities, corridors, homes, pairs,
trust, logit choices), the shops and the weather (hourly CSV). Policies see the world only
through `guard.WorldView` (hidden-truth wall). Design: docs/sim_design.md, ADR 009.
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta
from typing import Any

import numpy as np
import yaml

from bg.common import ids
from bg.common.config import Params, project_root
from bg.common.weather import HourlyWeather
from bg.sim import battery_physics as phys
from bg.sim.drivers import on_shift
from bg.sim.policies.base import ChargingPolicy
from bg.sim.stations import StationInventory, StationsStatic, build_stations
from bg.sim.v2.city import load_city
from bg.sim.v2.drivers import ERICK, DriversV2, build_drivers_v2
from bg.sim.v2.events import Event, affected
from bg.sim.v2.guard import GuardedPolicy
from bg.sim.v2.ripples import Ripples
from bg.sim.v2.shops import Shops, build_shops
from bg.sim.v2.sources import S
from bg.sim.v2.story import Story
from bg.sim.world import S_SHELF, S_VEHICLE, TickEvents, World, elapsed_s, iso

DECIDE_EVERY_S = 900.0  # drivers reconsider "swap now?" every 15 min
N_CAND = 4  # stations a driver considers (nearest open)
TOW_S = 90 * 60.0  # ran out on the road: towed / helped to the nearest station
LOW_POOR_SOC = 60.0  # a handed pack below this is a poor visit


class WorldV2(World):
    HOURLY_APPLY = False  # v3 re-applies its traffic factor every hour

    def __init__(
        self,
        city: str,
        sim_cfg: dict[str, Any],
        params: Params,
        policy: ChargingPolicy,
        start_ts: datetime,
        n_batteries: int | None = None,
        seed: int | None = None,
        story: bool = True,
        early_start_fix: bool = True,
        pack_kwh_2w: float | None = None,
    ):
        self.early_start_fix = early_start_fix
        self._kwh_2w = pack_kwh_2w
        self.city = load_city(city)
        seed_ = int(seed if seed is not None else sim_cfg["seed"])
        self.cor = self.city.corridors(
            seed_,
            S("trips.corridor_km_min"),
            S("trips.corridor_km_max"),
            S("trips.corridor_popularity_alpha"),
        )
        cfg = copy.deepcopy(sim_cfg)
        self.crn = bool(cfg["world"].get("crn", False))  # common random numbers (_r)
        self._crn: dict[tuple[int, int], np.random.Generator] = {}
        self._crn_day = -1
        cfg["world"]["bbox"] = dict(self.city.cfg["bbox"])
        cfg["world"]["timezone_offset_hours"] = self.city.tz_h
        # Fleet (ADR 024): packs per driver (not per vehicle-pack); stations sized for
        # ~40 visits a day. n_drivers / n_stations override (inventory sweeps, 5.0 world).
        n = int(n_batteries or cfg["world"]["n_batteries"])
        wc = cfg["world"]
        n_drv = int(wc.get("n_drivers") or round(n / float(wc["v2_packs_per_driver"])))
        n_stn = int(wc.get("n_stations") or round(n_drv / float(wc["v2_drivers_per_station"])))
        wc["drivers_per_battery"] = n_drv / n
        wc["stations_per_battery"] = n_stn / n
        self.story = Story() if story else None
        self.events: list[Event] = []
        super().__init__(cfg, params, policy, start_ts, n, seed_, None)
        self.policy = GuardedPolicy(policy, self)
        self.guardian = policy
        self.nudger: Any = None  # Part B nudge engine, attached with attach_nudger
        self.offer_log: list[tuple] = []  # (el, drv, kind, coins, minutes_true, accepted)
        self._init_v2()

    def attach_nudger(self, engine: Any) -> None:
        """Part B (outside the sim) sees the world through the guard, like the policy."""
        self.nudger = GuardedPolicy(engine, self)
        self.nudger_raw = engine

    def _eff_price(self, drv, kind: str):
        """Hidden truth (ADR 015): price in coins per minute of inconvenience, today. Base =
        rigidity x value of time; x drift, disappointment; first offers a little cheaper;
        detours dearer on his busy days. drv=None: everyone, base + drift + disappointment."""
        d = self.drivers
        idx = slice(None) if drv is None else drv
        base = d.rigidity[idx] * d.vot[idx] * float(self.p("coins.swap_redeem_coins_per_rupee"))
        z = self.will_z[idx] + self.disappoint[idx]
        if drv is not None:
            if self.offers_seen[drv] < S("willingness.novelty_offers"):
                z = z + S("willingness.novelty_log")
            if kind in ("redirect", "lookahead") and self.day_mult[drv] > S(
                "willingness.busy_ratio"
            ):
                z = z + S("willingness.busy_log")
        return base * np.exp(z)

    def settle_holds(self) -> None:
        """Review T1: headroom holds still open at the end of the run count as waiting."""
        hm = float(sum(self._held_min.values()))
        self._held_min.clear()
        self.v2["hold_min"] = self.v2.get("hold_min", 0.0) + hm
        self.v2["queue_min"] = self.v2.get("queue_min", 0.0) + hm

    def _stock_demand(self, d, n_s: int) -> np.ndarray:
        """Shelf packs (and so chargers) follow the drivers' home stations."""
        return np.bincount(d.home, weights=d.packs.astype(float), minlength=n_s) + 1.0

    def _r(self, purpose: int, ent: int) -> np.random.Generator:
        """Random stream for one purpose and one driver or station (CRN), or the shared
        stream when `world.crn` is off (the Session 10 behaviour, unchanged)."""
        if not self.crn:
            return self.rng_v2
        day = int((self.now - self.start_ts).total_seconds() // 86400)
        if day != self._crn_day:
            self._crn.clear()
            self._crn_day = day
        g = self._crn.get((purpose, ent))
        if g is None:
            g = self._crn[purpose, ent] = np.random.default_rng(
                (self.seed, 7600 + purpose, ent, day)
            )
        return g

    def _respond(self, drv: int, coins: int, minutes_true: float, kind: str = "") -> bool:
        """Hidden truth: the driver says yes if the coins (at their swap-redemption value)
        beat his inconvenience (minutes x his price today), with noise."""
        v = 1.0 / float(self.p("coins.swap_redeem_coins_per_rupee"))
        u = (coins - float(self._eff_price(drv, kind)) * minutes_true) * v
        self.offers_seen[drv] += 1
        return bool(self._r(1, drv).random() < 1.0 / (1.0 + np.exp(-u / self.noise)))

    def true_price(self) -> np.ndarray:
        """Evaluation only: each driver's base price in coins per minute of inconvenience."""
        d = self.drivers
        return d.rigidity * d.vot * float(self.p("coins.swap_redeem_coins_per_rupee"))

    def _el(self) -> float:
        return elapsed_s(self)

    def _shop_plug(self, b: int) -> bool:
        """The shop plugs a pack in on its own (hoarding, or ignoring the wait advice)."""
        if int(self.station[b]) in self._powered_off():
            return False
        return World.start_charging(
            self,
            b,
            float(self.p("charging.default_c_rate")),
            float(self.p("charging.baseline_target_soc_pct")),
        )

    def _detour_min(self, drv: int, s1: int) -> float:
        home = int(self.drivers.home[drv])
        return max(self._travel(drv, s1)[1] - self._travel(drv, home)[1], 0.0)

    def _book_ask(self, drv: int, s1: int, t_epoch: float, off: dict) -> bool:
        """Booked swap: 'next swap at s1 around t, pair reserved, +N coins'. Hidden truth:
        whether he turns up (his own reliability)."""
        mins = self._detour_min(drv, s1) + S("booking.hassle_min")
        # ADR 019: once he has kept a few bookings, the held pair at rush hour is worth
        # something to him by itself (the zero-cost reward), so fewer coins are needed
        hab = min(float(self.kept_n[drv]) / 3.0, 1.0) * S("incent.habit_rupees")
        price = float(self._eff_price(drv, "booking")) / float(
            self.p("coins.swap_redeem_coins_per_rupee")
        )
        mins = max(mins - hab / max(price, 1e-6), 0.0)
        ok = self._ask(drv, s1, off, mins, elapsed_s(self))
        if ok:
            self._book(drv, s1, t_epoch - self.start_ts.timestamp())
        return ok

    def _book(self, drv: int, s1: int, t_el: float) -> None:
        k = int(self.drivers.packs[drv])
        if drv in self.booking:
            self._release(drv, False)
        self.booking[drv] = {
            "s": s1,
            "t": t_el,
            "k": k,
            "show": bool(self._r(2, drv).random() < self.reliab[drv]),
            "hold": t_el - 2700.0,  # the pair is set aside from 45 min before
            "until": t_el + 1200.0,  # released if he has not come by then
        }
        self.reserved[s1] += k

    def _release(self, drv: int, kept: bool, where: int = -1) -> None:
        bk = self.booking.pop(drv, None)
        if bk is None:
            return
        if not kept and where < 0 and bk["show"]:  # a late show whose pair ran out
            self.lapsed[drv] = (int(bk["s"]), self._el() + 3 * 3600.0)
        if kept:
            self.kept_n[drv] += 1
        self.reserved[bk["s"]] = max(int(self.reserved[bk["s"]]) - bk["k"], 0)
        if kept:
            self.book_stats["kept"] += 1
        elif where >= 0:
            self.book_stats["elsewhere"] += 1
        else:
            self.book_stats["no_show"] += 1
        if self.nudger is not None:
            self.nudger.booking_outcome(self, drv, kept, bk["s"])

    def _handoff(self, drv: int, p10_epoch: float, p50_epoch: float, start: list[int]) -> bool:
        """ADR 018 (Guardian's call): his pair goes to the next customer now; replacement
        packs go on charge at once and are held from his new earliest arrival (P10).
        Shop instruction: 'give this pack to the next customer; your regular is covered'."""
        bk = self.booking.get(drv)
        if bk is None:
            return False
        t0 = self.start_ts.timestamp()
        bk["hold"] = p10_epoch - t0 - 600.0
        bk["until"] = max(bk["until"], p50_epoch - t0 + 1800.0)
        for b in start:
            self._shop_plug(int(b))
        self.late_stats["handoffs"] += 1
        self.handoff_days[self._day] = self.handoff_days.get(self._day, 0) + 1
        self._log_shop(
            int(bk["s"]), "handoff", "give this pack to the next customer; your regular is covered"
        )
        return True

    def _move_booking(self, drv: int, s1: int, t_epoch: float, start: list | None = None) -> None:
        """Guardian keeps its promise: 'your pair is at shop s1 at HH:MM' (he follows)."""
        bk = self.booking.get(drv)
        if bk is None:
            return
        t_el = t_epoch - self.start_ts.timestamp()
        bk.update(s=int(s1), t=t_el, hold=t_el - 2700.0, until=t_el + 1200.0)
        for b in start or []:
            self._shop_plug(int(b))
        self.late_stats["rebooked"] = self.late_stats.get("rebooked", 0) + 1

    def _hold_longer(self, drv: int, p50_epoch: float) -> None:
        """ADR 018: no replacement can be ready in time, so his pair stays held longer."""
        bk = self.booking.get(drv)
        if bk is None:
            return
        u = p50_epoch - self.start_ts.timestamp() + 1800.0
        if u > bk["until"]:
            bk["until"] = u
            self.late_stats["held_longer"] += 1

    def _slot_ask(self, drv: int, s1: int, hod: float, off: dict) -> bool:
        """Standing slot: 'your usual pair at s1, every day ~hod, reserved'."""
        mins = self._detour_min(drv, s1) + S("booking.hassle_min")
        ok = self._ask(drv, s1, off, mins, elapsed_s(self))
        if ok:
            self.slot[drv] = {
                "s": s1,
                "hod": hod,
                "day0": self._day,
                "coins": int(off["coins"]),
                "min": mins,
            }
        return ok

    def _slot_day(self) -> None:
        """Each morning a slot driver confirms today's slot (or skips it): coins fall week by
        week (full, half, then none); the reserved pair and no queue keep their worth."""
        if not self.slot or self.nudger is None:
            return
        v = 1.0 / float(self.p("coins.swap_redeem_coins_per_rupee"))
        loc = self.now + self.tz
        mid = loc.replace(hour=0, minute=0, second=0, microsecond=0) - self.tz
        mid_el = (mid - self.start_ts).total_seconds()
        for drv, sl in self.slot.items():
            wk = (self._day - sl["day0"]) // 7
            coins = sl["coins"] if wk == 0 else sl["coins"] // 2 if wk == 1 else 0
            u = (coins - float(self._eff_price(drv, "slot")) * sl["min"]) * v + S(
                "booking.priority_rupees"
            )
            keep = not self.off_today[drv] and self._r(3, drv).random() < 1 / (
                1 + np.exp(-u / self.noise)
            )
            if keep:
                t_el = mid_el + 3600.0 * sl["hod"]
                self._book(drv, sl["s"], t_el)
                self.book_stats["slot_days"] += 1
                self.nudger.slot_confirmed(
                    self, drv, sl["s"], t_el + self.start_ts.timestamp(), coins
                )
            else:
                self.book_stats["slot_skips"] += 1
                self.nudger.slot_skipped(self, drv)

    def _disappoint(self, drv: int, why: str, s: int) -> None:
        self.disappoint[drv] += S("willingness.disappoint_log")
        self._log(drv, "nudge_disappointment", why, station=s)

    def _lookahead_ask(self, drv: int, s1: int, off: dict) -> bool:
        """Look-ahead offer made ahead of the swap: 'swap at s1 when you need to'."""
        home = int(self.drivers.home[drv])
        extra = max(self._travel(drv, s1)[1] - self._travel(drv, home)[1], 0.0) + 2.0
        el = elapsed_s(self)
        ok = self._ask(drv, s1, off, extra, el)
        if ok:
            self.la_target[drv] = s1
            self.la_until[drv] = el + 3600.0 * (float(off.get("eta_h", 2.0)) + 2.0)
            self.la_off[drv] = off
        return ok

    def _ask(self, drv: int, s: int, off: dict, minutes_true: float, el: float) -> bool:
        ok = self._respond(drv, int(off["coins"]), minutes_true, off["kind"])
        self.offer_log.append((el, drv, off["kind"], int(off["coins"]), minutes_true, int(ok)))
        self.nudger.result(self, drv, off, ok)
        self._log(
            drv,
            "offer_accepted" if ok else "offer_ignored",
            off["kind"],
            station=s,
            value=float(off["coins"]),
        )
        return ok

    # ------------------------------------------------------------------ construction hooks

    def _make_weather(self, params: Params, w: dict[str, Any]):
        return HourlyWeather(project_root() / self.city.cfg["weather"]["csv"], self.city.tz_h)

    def _make_stations(self, n_stn: int, params: Params) -> StationsStatic:
        c = self.city
        bbox = {
            "lat_min": float(np.percentile(c.node_lat, 3)),
            "lat_max": float(np.percentile(c.node_lat, 97)),
            "lon_min": float(np.percentile(c.node_lon, 3)),
            "lon_max": float(np.percentile(c.node_lon, 97)),
        }
        st = build_stations(n_stn, bbox, self.rng, params)  # draws (zone, offsets, weights)
        st.lat, st.lon = self._grid_sites(n_stn, bbox)
        for i in range(n_stn):  # on the road graph
            k = c.nearest_node(st.lat[i], st.lon[i])
            st.lat[i], st.lon[i] = c.node_lat[k], c.node_lon[k]
        mf = project_root() / c.cfg["stations"]["manual_file"]
        if mf.exists():
            for e in (yaml.safe_load(mf.read_text(encoding="utf-8")) or {}).get("stations") or []:
                if not e.get("source"):
                    raise ValueError(f"{mf.name}: {e.get('id')} has no source")
                i = int(str(e["id"]).removeprefix("STN"))
                if i < n_stn:
                    st.lat[i], st.lon[i] = float(e["lat"]), float(e["lon"])
        d2 = (st.lat[:, None] - st.lat[None, :]) ** 2 + (st.lon[:, None] - st.lon[None, :]) ** 2
        np.fill_diagonal(d2, np.inf)
        st.nearest_other = np.argmin(d2, axis=1).astype(np.int32)
        # demand: corridor popularity around each station
        d_c = np.hypot(
            st.lat[:, None] - self.cor.mid_lat[None, :], st.lon[:, None] - self.cor.mid_lon[None, :]
        )
        near = d_c.argmin(axis=0)
        st.demand_weight = np.bincount(near, weights=self.cor.weight, minlength=n_stn) + 0.02
        return st

    def _grid_sites(self, n: int, bbox: dict) -> tuple[np.ndarray, np.ndarray]:
        """Synthetic grid: the finest square grid whose cells holding corridor traffic number
        at least n; the n busiest cells get a station (cell centre of corridor points)."""
        cor = self.cor
        owner = np.repeat(np.arange(cor.n), np.diff(cor.off))
        w = cor.weight[owner] / np.diff(cor.off)[owner]
        best = None
        for cell_km in np.arange(0.6, 12.0, 0.2):
            dlat, dlon = cell_km / 111.0, cell_km / (111.0 * np.cos(np.radians(cor.lat.mean())))
            r = np.floor((cor.lat - bbox["lat_min"]) / dlat).astype(np.int64)
            q = np.floor((cor.lon - bbox["lon_min"]) / dlon).astype(np.int64)
            key = r * 100000 + q
            uk, inv = np.unique(key, return_inverse=True)
            if uk.size < n:
                break
            best = (inv, uk.size)
        inv, m = best if best is not None else (np.zeros(cor.lat.size, dtype=np.int64), 1)
        tot = np.bincount(inv, weights=w, minlength=m)
        top = np.argsort(-tot)[:n]
        lat = np.bincount(inv, weights=w * cor.lat, minlength=m)[top] / tot[top]
        lon = np.bincount(inv, weights=w * cor.lon, minlength=m)[top] / tot[top]
        if lat.size < n:  # tiny worlds: repeat with jitter
            k = n - lat.size
            lat = np.concatenate([lat, lat[np.arange(k) % lat.size] + 0.002])
            lon = np.concatenate([lon, lon[np.arange(k) % lon.size] + 0.002])
        return lat, lon

    def _make_drivers(self, n_drv: int, params: Params) -> DriversV2:
        return build_drivers_v2(
            n_drv,
            self.city,
            self.cor,
            self.stations.lat,
            self.stations.lon,
            np.random.default_rng((self.seed, 7200)),
            params,
        )

    def _init_hours(self, seed: int) -> None:
        n_s = self.stations.n
        rng = np.random.default_rng((seed, 9002))
        is24 = np.zeros(n_s, dtype=bool)
        is24[rng.choice(n_s, size=int(round(S("stations.share_24h") * n_s)), replace=False)] = True
        self.open_h = np.where(is24, 0.0, S("stations.open_h"))
        self.close_h = np.where(is24, 24.0, S("stations.close_h"))
        for sid, (o, c) in (self.city.cfg["stations"].get("hours_overrides") or {}).items():
            i = int(str(sid).removeprefix("STN"))
            if i < n_s:
                self.open_h[i], self.close_h[i] = float(o), float(c)
                is24[i] = o <= 0 and c >= 24
        self.is24 = is24
        self.nearest_24h = np.full(n_s, -1, dtype=np.int32)
        if is24.any():
            c24 = np.nonzero(is24)[0]
            d = np.hypot(
                self.stations.lat[:, None] - self.stations.lat[c24][None, :],
                self.stations.lon[:, None] - self.stations.lon[c24][None, :],
            )
            self.nearest_24h = c24[d.argmin(axis=1)].astype(np.int32)

    def _init_batteries(self) -> None:
        super()._init_batteries()
        d, n_s = self.drivers, self.stations.n
        rng = np.random.default_rng((self.seed, 7203))
        self.shops: Shops = build_shops(n_s, self.seed)
        # second pack for e-rickshaws, from the shelf packs
        self.driver_batt2 = np.full(d.n, -1, dtype=np.int32)
        shelf = np.nonzero(self.state == S_SHELF)[0]
        pairs = np.nonzero(d.packs == 2)[0]
        if pairs.size > shelf.size:
            raise ValueError("not enough packs for the e-rickshaw pairs")
        take = rng.choice(shelf, size=pairs.size, replace=False)
        self.driver_batt2[pairs] = take
        self.state[take] = S_VEHICLE
        self.station[take] = -1
        self.driver_of[take] = pairs
        self.soc[take] = self.soc[self.driver_batt[pairs]]
        # restock the rest by demand x the shop's stock level, rebuild the inventory
        rest = np.nonzero(self.state == S_SHELF)[0]
        demand = self._stock_demand(d, n_s)
        w = demand * self.shops.stock_mult
        self.station[rest] = rng.choice(n_s, size=rest.size, p=w / w.sum())
        amb = self.weather.ambient_c(self.start_ts)
        self.temp[rest] = amb + self.stations.shelf_offset_c[self.station[rest]]
        stock = np.bincount(self.station[rest], minlength=n_s)
        p = self.p
        self.stations.n_chargers = np.maximum(
            2, np.round(stock * p("stations.chargers_per_pack"))
        ).astype(np.int32)
        self.stations.n_slots = np.ceil(stock * p("stations.slots_per_pack")).astype(np.int32)
        self.inventory = StationInventory(n_s, self.stations.n_chargers)
        for b in rest:
            s = int(self.station[b])
            g = self.inventory.ready if self.soc[b] >= self.full_soc else self.inventory.waiting
            g[s][int(b)] = None
        pack_wh = float(p("battery.nominal_kwh")) * 1000.0
        self._drain_pct_h = d.avg_speed_kmh * d.wh_per_km / d.packs / pack_wh * 100

    def _init_v2(self) -> None:
        d, n_s = self.drivers, self.stations.n
        self.pack_wh = float(self.p("battery.nominal_kwh")) * 1000.0
        self.trust = np.full((d.n, n_s), S("trust.prior"), dtype=np.float32)
        self.cur_cor = d.corridor[:, 0].copy()
        rng = np.random.default_rng((self.seed, 7204))
        self.pos_km = rng.uniform(0, self.cor.length_km[self.cur_cor])
        self.dir = np.where(rng.random(d.n) < 0.5, 1.0, -1.0)
        self.off_today = np.zeros(d.n, dtype=bool)
        self.det_lat = np.zeros(d.n)
        self.det_lon = np.zeros(d.n)
        self.next_decide = np.zeros(d.n)
        self.tow_until = np.full(d.n, np.inf)
        self.was_on = np.zeros(d.n, dtype=bool)
        self.park_soc = np.full(d.n, np.nan)
        self.park_t = np.full(d.n, np.nan)
        self.visits_month = np.zeros(d.n, dtype=np.int32)
        self.km_today = np.zeros(d.n)
        self.km_factor = np.ones(d.n)
        self.day_mult = np.ones(d.n)  # today's trip volume vs normal (hidden)
        # ADR 015: willingness changes (hidden)
        self.will_z = np.zeros(d.n)  # slow drift of the log price
        self.disappoint = np.zeros(d.n)  # log price added by broken promises, fades
        self.offers_seen = np.zeros(d.n, dtype=np.int32)
        self.la_target = np.full(d.n, -1)
        self.la_until = np.zeros(d.n)
        self.la_off: dict[int, dict] = {}
        self.promise: dict[int, tuple] = {}  # drv -> (station, kind, stated min, true min)
        self.price_daily: list[np.ndarray] = []  # evaluation: his price that day
        self.nudge_stats = {"broken_promises": 0, "long_detours": 0, "best_time_follow": 0}
        self.day_mult_log: list[np.ndarray] = []
        self.speed_factor = np.ones(d.n)
        self.cor_mates = {
            int(c): np.nonzero(d.corridor[:, 0] == c)[0] for c in np.unique(d.corridor[:, 0])
        }
        self.drv_lat = d.res_lat.copy()
        self.drv_lon = d.res_lon.copy()
        self._day = None
        self._month = None
        self._hour = None
        self._held_min: dict[int, float] = {}  # fix 2 headroom waits not yet served
        self._part_drv: set[int] = set()  # left the last swap with a partial pack
        self._om, self._om_t = None, None  # real open mask cache for start_charging (W3)
        self._win_topups_only = bool(S("swaps.window_topups_only"))  # calibration v4
        self._pub_hours = bool(S("swaps.published_hours_on_arrival"))  # note 7 (v4)
        self._wait_max_min = float(S("swaps.wait_for_opening_max_min"))
        self.v2 = {  # sim-side measurements (hidden; validation only)
            "visits": 0,
            "packs_moved": 0,
            "ran_out_road": 0,
            "stranded_station": 0,
            "trust_switches": 0,
            "habit_swaps": 0,
            "poor_visits": 0,
            "travel_min": 0.0,
            "forced_safety": 0,
            "wasted_trips": 0,
            "evening_topups": 0,
            "blocked_no_open": 0,
        }
        self.day_km: list[np.ndarray] = []
        self.visit_log: list[tuple] = []  # (elapsed s, drv, station, soc_in, packs, reason, poor)
        self.evening: list[tuple] = []  # (drv, local day, soc at parking, hours parked)
        self.rng_v2 = np.random.default_rng((self.seed, 7205))
        self.ret_soc = self.soc.copy()  # charge at return (evaluation diagnostics)
        self.partial_diag: list[dict] = []
        # 2W pack size (A4 sweep): a smaller 2W pack drains faster; modelled as more energy
        # per km against the common pack model (same chemistry, fewer cells)
        kwh = float(self.p("battery.nominal_kwh"))
        k2 = S("swaps.pack_kwh_2w") if self._kwh_2w is None else float(self._kwh_2w)
        self.e_scale = np.where(d.seg3 != ERICK, kwh / k2, 1.0)
        # Realism (ADR 010): drivers know their station's hours. An early starter whose
        # station opens after his shift starts tops up in the evening for the commute and the
        # first trips until it opens (or relies on a 24-hour station if that needs > 95 %).
        home = d.home
        lead_h = (self.open_h[home] - d.shift_start_h) % 24.0
        self.early = ~self.is24[home] & (lead_h > 0) & (lead_h < 6)
        morning_km = d.commute_km + lead_h * d.avg_speed_kmh
        self.morning_need = (
            morning_km * d.wh_per_km * self.e_scale / d.packs / self.pack_wh * 100.0
            + d.threshold_soc
        )
        self.topped_day = np.full(d.n, -1)
        self.stranded_hours: list[float] = []
        self.wom = S("trust.word_of_mouth_share")
        self.k_safety = S("choice.safety_rupees_per_pct")
        self.noise = S("choice.noise_scale_rupees")
        self.w_trust = S("trust.weight_rupees")
        self.circ = S("choice.circuity")
        self.travel_kmh = np.where(
            d.seg3 == ERICK, S("choice.travel_speed_erickshaw_kmh"), S("choice.travel_speed_2w_kmh")
        )
        # Session 8 / ADR 017: bookings and standing slots (driver side), ripples
        r4 = np.random.default_rng((self.seed, 7402))
        self.reliab = r4.beta(S("booking.reliability_a"), S("booking.reliability_b"), d.n)
        self.booking: dict[int, dict] = {}
        self.slot: dict[int, dict] = {}
        self.reserved = np.zeros(n_s, dtype=np.int64)
        self.book_stats = {"kept": 0, "no_show": 0, "elsewhere": 0, "slot_days": 0, "slot_skips": 0}
        self.ripple = Ripples(self)
        # ADR 018: late reservations; ADR 019 habit value; ADR 020 life events and EWA
        self.kept_n = np.zeros(d.n, dtype=np.int32)
        self.pause_from = np.full(d.n, np.inf)
        self.pause_to = np.full(d.n, np.inf)
        self.lapsed: dict[int, tuple[int, float]] = {}  # drv -> (station, until): booking ran out
        self.late_stats = {"late": 0, "tapped": 0, "handoffs": 0, "held_longer": 0, "broken": 0}
        self.handoff_days: dict[int, int] = {}
        self.broken_diag: list[dict] = []
        self.life_stats = {"delays": 0, "sick": 0, "festival": 0}
        self.ewa_phi, self.ewa_delta = S("ewa.phi"), S("ewa.delta")
        self.ewa_rho = self.ewa_phi * (1.0 - S("ewa.kappa"))
        self.ewa_neutral = self.w_trust * S("trust.prior")
        self.ewa_A = np.full((d.n, n_s), self.ewa_neutral)
        self.ewa_N = np.ones(d.n)

    # ------------------------------------------------------------------ helpers

    def _ld(self, ts: datetime | None = None) -> int:
        return int(((ts or self.now) + self.tz).toordinal())

    def _log(
        self,
        drv: int,
        event: str,
        reason: str,
        station: int = -1,
        soc: float = float("nan"),
        value: float = float("nan"),
    ) -> None:
        if self.story is not None:
            loc = self.now + self.tz
            self.story.add(
                loc.date().isoformat(),
                iso(self.now),
                "driver",
                self.driver_ids[drv],
                event,
                reason,
                self.station_ids[station] if station >= 0 else "",
                round(float(soc), 2),
                float(value),
            )

    def _log_shop(self, s: int, event: str, reason: str) -> None:
        if self.story is not None:
            loc = self.now + self.tz
            self.story.add(
                loc.date().isoformat(),
                iso(self.now),
                "shop",
                self.station_ids[s],
                event,
                reason,
                self.station_ids[s],
            )

    def add_event(self, ev: Event) -> dict:
        """Register an event; returns its affected set."""
        self.events.append(ev)
        if ev.kind == "shop_closure":
            self.closures.append(
                {
                    "station": ev.station,
                    "start": ev.start,
                    "end": ev.end,
                    "announced_at": ev.announced_at if ev.planned else None,
                }
            )
        return affected(self, ev)

    def open_mask(self, ts: datetime | None = None) -> np.ndarray:
        m = super().open_mask(ts)
        if not hasattr(self, "shops"):
            return m
        return m & self.shops.available(
            self.local_hour(ts or self.now), self.open_h, self.close_h, self.is24
        )

    def _powered_off(self) -> set[int]:
        return {e.station for e in self.events if e.kind == "power_cut" and e.active(self.now)}

    def start_charging(self, b: int, c_rate: float, target_soc: float) -> bool:
        s = int(self.station[b])
        if s >= 0:
            if self._om_t != self.now:  # Session 11 (W3): Guardian plans on the published
                self._om, self._om_t = self.open_mask(), self.now  # hours; staff at a shop
            if not self._om[s]:  # that is really shut (closed day, lunch, closure) cannot plug
                return False
            if s in self._powered_off():
                return False
            if (
                not self.ripple.full_comp
                and type(self.guardian).__name__ != "BaselinePolicy"  # shop's own plugging
                and self._r(4, s).random() > self.ripple.comp[s]
            ):  # shop ignored Guardian's command (review C3: reacting compliance)
                return False
        return super().start_charging(b, c_rate, target_soc)

    def _shift_h(self) -> np.ndarray:
        d = self.drivers
        return (self.local_hour(self.now) - d.shift_start_h) % 24.0

    def _on_shift(self) -> np.ndarray:
        d = self.drivers
        return (
            on_shift(self.local_hour(self.now), d.shift_start_h, d.shift_len_h)
            & ~self.off_today
            & (self.blocked_until <= elapsed_s(self))
            & ~((self.pause_from <= elapsed_s(self)) & (elapsed_s(self) < self.pause_to))
        )

    def _on_duty(self) -> np.ndarray:
        """Driving: on shift, not on the break, not waiting for a tow."""
        d = self.drivers
        h = self._shift_h()
        brk = (h >= d.break_at_h) & (h < d.break_at_h + d.break_len_h)
        return self._on_shift() & ~brk & (self.tow_until == np.inf)

    # ------------------------------------------------------------------ daily

    def _new_day(self, day: int) -> None:
        d = self.drivers
        if self._day is not None:
            self.day_km.append(self.km_today.copy())
        self.km_today[:] = 0.0
        self._day = day
        rng = np.random.default_rng((self.seed, 7206, day))
        self.shops.new_day(day, self.seed)
        self.ripple.new_day(self, day)
        for s in np.nonzero(self.shops.closed_today)[0]:
            self._log_shop(int(s), "closed_day", "shop closed today (unannounced)")
        self.off_today = rng.random(d.n) < S("subscription.days_off_per_month") / 30.0
        self._life_events(day)
        # Busy and quiet days (T1 realism, ADR 014): more or fewer trips today, so faster or
        # slower drain. Own random stream, so every other daily draw is unchanged.
        sd = S("trips.day_to_day_sd")
        r2 = np.random.default_rng((self.seed, 7207, day))
        self.day_mult = np.exp(r2.normal(-0.5 * sd * sd, sd, d.n)) if sd > 0 else np.ones(d.n)
        self.day_mult_log.append(self.day_mult.copy())
        rho, sdz = S("willingness.drift_rho"), S("willingness.drift_sd")
        r3 = np.random.default_rng((self.seed, 7208, day))
        self.will_z = rho * self.will_z + sdz * np.sqrt(1 - rho * rho) * r3.standard_normal(d.n)
        self.disappoint *= S("willingness.disappoint_keep")
        self.price_daily.append(self._eff_price(None, "").astype(np.float32))
        backup = rng.random(d.n) < S("trips.backup_corridor_prob")
        which = rng.integers(1, 3, d.n)
        self.cur_cor = np.where(backup, d.corridor[np.arange(d.n), which], d.corridor[:, 0])
        self.pos_km = np.minimum(self.pos_km, self.cor.length_km[self.cur_cor])
        ang = rng.uniform(0, 2 * np.pi, d.n)
        self.det_lat = d.detour_km * np.sin(ang) / 111.0
        self.det_lon = (
            d.detour_km
            * np.cos(ang)
            / (111.0 * np.cos(np.radians(self.city.cfg["weather"]["lat"])))
        )
        # old bad experiences fade back towards the prior
        prior = S("trust.prior")
        k = 1.0 - 0.5 ** (1.0 / S("trust.recovery_half_life_days"))
        low = self.trust < prior
        self.trust[low] += (prior - self.trust[low]) * k
        if self.story is not None:
            for i in np.nonzero(self.off_today)[0][:]:
                self._log(int(i), "day_off", "subscription day off")
            for i in np.nonzero(backup & ~self.off_today)[0]:
                self._log(int(i), "backup_corridor", "works a backup corridor today")
        month = (self.now + self.tz).month
        if month != self._month:
            self._month = month
            self.visits_month[:] = 0
        self._slot_day()

    FESTIVALS = {  # approximate dates (assumption); story label "festival"
        "2026-03-04",
        "2026-03-20",
        "2026-08-28",
        "2026-10-20",
        "2026-11-08",
        "2026-11-09",
        "2027-03-22",
        "2027-10-29",
    }

    def _life_events(self, day: int) -> None:
        """ADR 020: two mechanisms only, a day off and a plan delay (a stop mid-shift).
        Festival / sick / errand are labels for the story log."""
        d = self.drivers
        rng = np.random.default_rng((self.seed, 7209, day))
        sick = rng.random(d.n) < S("life.sick_prob_per_day")
        fest = (self.now + self.tz).date().isoformat() in self.FESTIVALS
        festoff = rng.random(d.n) < (S("life.festival_off_prob") if fest else 0.0)
        new_off = (sick | festoff) & ~self.off_today
        self.off_today |= new_off
        self.life_stats["sick"] += int((sick & new_off).sum())
        self.life_stats["festival"] += int((festoff & new_off).sum())
        delay = (rng.random(d.n) < S("life.delay_prob_per_day")) & ~self.off_today
        loc = self.now + self.tz
        mid = loc.replace(hour=0, minute=0, second=0, microsecond=0) - self.tz
        mid_el = (mid - self.start_ts).total_seconds()
        start_h = d.shift_start_h + rng.uniform(0.5, 1.0, d.n) * np.maximum(
            d.shift_len_h - 1.5, 0.5
        )
        dur = S("life.delay_median_min") * np.exp(S("life.delay_sd_log") * rng.standard_normal(d.n))
        self.pause_from = np.where(delay, mid_el + 3600.0 * start_h, np.inf)
        self.pause_to = np.where(delay, self.pause_from + 60.0 * dur, np.inf)
        self.life_stats["delays"] += int(delay.sum())
        if self.story is not None:
            labels = ("family errand", "feeling unwell", "festival visit", "police check")
            for i in np.nonzero(delay)[0]:
                self._log(int(i), "plan_delay", labels[int(rng.integers(4))])
            for i in np.nonzero(new_off)[0]:
                self._log(int(i), "day_off", "festival" if festoff[i] else "sick day")

    def _late_shift(self, drv: int) -> bool:
        d = self.drivers
        left = (d.shift_start_h[drv] + d.shift_len_h[drv] - self.local_hour(self.now)) % 24.0
        return float(left) <= S("life.fatigue_last_h")

    def _ewa(self, drv: int, s: int, pay: float) -> None:
        """Experience-weighted attraction (Camerer and Ho 1999): every shop's attraction
        decays; the visited shop gets the payoff, the others delta x a neutral payoff."""
        n0 = float(self.ewa_N[drv])
        n1 = self.ewa_rho * n0 + 1.0
        a = self.ewa_A[drv]
        old = float(a[s])
        a[:] = (self.ewa_phi * n0 * a + self.ewa_delta * self.ewa_neutral) / n1
        a[s] = (self.ewa_phi * n0 * old + pay) / n1
        self.ewa_N[drv] = n1

    def _apply_events(self) -> None:
        self.km_factor[:] = 1.0
        self.speed_factor[:] = 1.0
        self.ripple.travel_mult = 1.0
        for e in self.events:
            if e.kind == "rain" and e.active(self.now):
                self.km_factor *= e.magnitude
                self.ripple.travel_mult = S("chaos.rain_travel_mult")
                continue
            if not e.active(self.now) or e.kind in ("shop_closure", "power_cut"):
                continue
            hit = affected(self, e)["drivers"]
            if e.kind == "road_jam":
                self.speed_factor[hit] = e.magnitude
            elif e.kind == "demand_surge":
                self.km_factor[hit] = e.magnitude
            elif e.kind == "road_blockage":
                d = self.drivers
                self.cur_cor[hit] = d.corridor[hit, 1]
        for s in self._powered_off():
            for b in list(self.inventory.charging[s]):
                self.stop_charging(int(b))

    # ------------------------------------------------------------------ step

    def step(self, dt_s: float) -> TickEvents:
        nxt = self.now + timedelta(seconds=dt_s)
        day = self._ld(nxt)
        if day != self._day:
            self.now, prev = nxt, self.now
            self._new_day(day)
            self.now = prev
        hour = int(self.local_hour(nxt))
        if hour != self._hour:
            self._hour = hour
            self.now, prev = nxt, self.now
            if self.events or self.HOURLY_APPLY:  # v3: traffic every hour (review V1)
                self._apply_events()
            self._shop_reports()
            self.ripple.hourly(self)
            if self.nudger is not None:
                self.nudger.hourly(self)
            self.now = prev
        return super().step(dt_s)

    def _shop_reports(self) -> None:
        m = self.open_mask()
        inv = self.inventory
        for s in np.nonzero(m)[0]:
            s = int(s)
            if not any(self.soc[b] >= 50.0 for b in (*inv.ready[s], *inv.charging[s])):
                self.shops.report(
                    s, s, "no_stock", iso(self.now), "no pack above 50 % on the shelf"
                )
                self._log_shop(s, "report", "no_stock")

    def _drive(self, dt_s: float) -> None:
        d = self.drivers
        on = self._on_shift()
        work = self._on_duty()
        # shift transitions: evening pack log (data only)
        ended = self.was_on & ~on & ~self.off_today
        started = ~self.was_on & on
        el = elapsed_s(self)
        for i in np.nonzero(ended)[0]:
            self.park_soc[i], self.park_t[i] = self.soc[self.driver_batt[i]], el
            self._log(int(i), "parked_for_night", "shift ended", soc=self.park_soc[i])
        for i in np.nonzero(started & ~np.isnan(self.park_t))[0]:
            h = (el - self.park_t[i]) / 3600.0
            self.evening.append((int(i), self._day, float(self.park_soc[i]), float(h)))
            self._log(
                int(i), "left_home", "shift started", soc=self.soc[self.driver_batt[i]], value=h
            )
            self.park_t[i] = np.nan
        self.was_on = on

        b1, b2 = self.driver_batt, self.driver_batt2
        two = b2 >= 0
        soc = self.soc[b1]
        noise = 1.0 + self.speed_noise * self.rng.standard_normal(d.n)
        speed = d.avg_speed_kmh * noise * self.km_factor * self.speed_factor * self.day_mult
        speed = np.maximum(speed, 0.0)
        km = np.where(work & (soc > 0), speed * dt_s / 3600.0, 0.0)
        e_pack = km * d.wh_per_km * self.e_scale / d.packs
        volts = phys.ocv(soc, self.spec)
        cur = e_pack / (dt_s / 3600.0) / volts
        self.soc[b1] = phys.discharge(soc, e_pack, self.spec)
        self.current[b1] = cur
        if two.any():
            s2 = self.soc[b2[two]]
            self.soc[b2[two]] = phys.discharge(s2, e_pack[two], self.spec)
            self.current[b2[two]] = cur[two]
        self.odo += km
        self.km_today += km

        # ran out on the road (battery empty while working)
        out = np.nonzero(work & (self.soc[b1] <= 0.5) & (soc > 0.5))[0]
        for i in out:
            self.v2["ran_out_road"] += 1
            self.tow_until[i] = el + TOW_S
            self._log(int(i), "ran_out_on_road", "battery empty while working", soc=self.soc[b1[i]])

        # position: commute legs at the ends of the shift, the corridor in between
        h = self._shift_h()
        com_h = d.commute_km / np.maximum(d.avg_speed_kmh, 1.0)
        self.pos_km = self.pos_km + self.dir * np.where(work, km, 0.0)
        L = self.cor.length_km[self.cur_cor]
        over, under = self.pos_km > L, self.pos_km < 0
        self.pos_km = np.where(
            over, 2 * L - self.pos_km, np.where(under, -self.pos_km, self.pos_km)
        )
        self.dir = np.where(over, -1.0, np.where(under, 1.0, self.dir))
        self.pos_km = np.clip(self.pos_km, 0.0, L)
        clat, clon = self.cor.position(self.cur_cor, self.pos_km)
        clat, clon = clat + self.det_lat, clon + self.det_lon
        f_in = np.clip(h / np.maximum(com_h, 1e-6), 0, 1)
        f_out = np.clip((d.shift_len_h - h) / np.maximum(com_h, 1e-6), 0, 1)
        f = np.where(on, np.minimum(f_in, f_out), 0.0)
        self.drv_lat = d.res_lat + f * (clat - d.res_lat)
        self.drv_lon = d.res_lon + f * (clon - d.res_lon)

    # ------------------------------------------------------------------ swaps

    def _travel(self, drv: int, s: int) -> tuple[float, float]:
        """(road km, minutes) from the driver to station s."""
        dk = (
            float(
                np.hypot(
                    self.drv_lat[drv] - self.stations.lat[s],
                    (self.drv_lon[drv] - self.stations.lon[s]) * 0.877,
                )
            )
            * 111.0
        )
        km = dk * self.circ
        return km, km / float(self.travel_kmh[drv]) * 60.0 * self.ripple.travel_mult

    def _pub_open_in_h(self, s: int, h: float) -> float:
        """Hours until shop s is open by its published hours (and published lunch break) at
        local hour h: 0 if open, inf if not today."""
        if self.is24[s]:
            return 0.0
        o, c = float(self.open_h[s]), float(self.close_h[s])
        if h < o:
            return o - h
        if h >= c:
            return np.inf
        sh = self.shops
        if sh.lunch[s]:
            l0 = float(sh.lunch_start_h[s])
            l1 = l0 + float(sh.lunch_len_h[s])
            if l0 <= h < l1:
                return l1 - h
        return 0.0

    def _published_order(self, drv: int, order: list[int], el: float) -> list[int]:
        """Note 7 (v4): drivers know published hours and do not drive to a shop that will
        be shut on arrival. If none of the shops is open on arrival but one opens within
        `swaps.wait_for_opening_max_min`, the driver waits for it (assumption): the wait
        is queue time (driver minutes) and he goes when it opens."""
        h = self.local_hour(self.now)
        ok, wait = [], []
        for s in order:
            gap = self._pub_open_in_h(s, (h + self._travel(drv, s)[1] / 60.0) % 24)
            if gap == 0.0:
                ok.append(s)
            elif gap * 60.0 <= self._wait_max_min:
                wait.append((gap, s))
        if ok:
            return ok
        self.v2["skipped_published_shut"] = self.v2.get("skipped_published_shut", 0) + 1
        if wait:
            gap, s = min(wait)
            self.v2["waits_for_opening"] = self.v2.get("waits_for_opening", 0) + 1
            self.v2["queue_min"] = self.v2.get("queue_min", 0.0) + gap * 60.0
            self.next_swap_ok[drv] = el + gap * 3600.0
            self.next_decide[drv] = el + gap * 3600.0
        return []

    def _candidates(self, drv: int, is_open: np.ndarray) -> list[int]:
        st = self.stations
        dd = np.hypot(st.lat - self.drv_lat[drv], (st.lon - self.drv_lon[drv]) * 0.877)
        dd = np.where(is_open, dd, np.inf)
        k = min(N_CAND, int(np.isfinite(dd).sum()))
        if k == 0:
            return []
        idx = np.argpartition(dd, k - 1)[:k]
        return [int(x) for x in idx[np.argsort(dd[idx])]]

    def _need_soc(self, drv: int, km: float) -> float:
        d = self.drivers
        return (
            km
            * float(d.wh_per_km[drv] * self.e_scale[drv])
            / float(d.packs[drv])
            / self.pack_wh
            * 100.0
        )

    def _in_peak(self, h: float) -> bool:
        return (S("swaps.peak_morning_start_h") <= h < S("swaps.peak_morning_end_h")) or (
            S("swaps.peak_evening_start_h") <= h < S("swaps.peak_evening_end_h")
        )

    def _swaps(self, ev: TickEvents) -> None:
        d = self.drivers
        el = elapsed_s(self)
        on = self._on_shift()
        soc = self.soc[self.driver_batt]
        h = self.local_hour(self.now)
        is_open = self.open_mask()
        # what drivers expect: the usual hours (lunch breaks, closed days and surprise
        # closures are found on arrival); announced closures for drivers who know
        expect = (self.open_h <= h) & (h < self.close_h)
        if self.early_start_fix:  # regular lunch breaks are known (ADR 010)
            sh = self.shops
            expect &= ~(
                sh.lunch
                & (h >= sh.lunch_start_h)
                & (h < sh.lunch_start_h + sh.lunch_len_h)
                & ~self.is24
            )
        known = np.zeros_like(expect)
        for c in self.known_closures(self.now):
            if c["start"] <= self.now < c["end"]:
                known[c["station"]] = True
        # towed drivers: swap at the nearest open station once help arrives
        for drv in np.nonzero(self.tow_until <= el)[0]:
            drv = int(drv)
            self.tow_until[drv] = np.inf
            c = self._candidates(drv, is_open)
            if c:
                self._visit(drv, [c[0]], ev, "tow", el)
        if self.early_start_fix:
            left = (d.shift_start_h + d.shift_len_h - h) % 24.0
            ev_need = np.nonzero(
                on
                & self.early
                & (left <= 2.0)
                & (soc < self.morning_need)
                & (self.morning_need <= 95.0)
                & (self.topped_day != self._day)
                & (self.next_swap_ok <= el)
                & (self.tow_until == np.inf)
            )[0]
            for drv in ev_need:
                drv = int(drv)
                self.topped_day[drv] = self._day
                c = self._candidates(drv, (self.open_h <= h) & (h < self.close_h))
                if c:
                    self.v2["evening_topups"] += 1
                    self._visit(drv, c, ev, "evening top-up for an early start", el)
        if self.booking and self.nudger is not None and el >= getattr(self, "_next_late", 0.0):
            self._next_late = el + 600.0
            for drv, bk in self.booking.items():  # ADR 018: a late booked driver may tap
                paused = self.pause_from[drv] <= el < self.pause_to[drv]
                if (
                    paused
                    and bk["show"]
                    and not bk.get("late")
                    and self.pause_to[drv] > bk["t"] - 1800.0
                    and el >= bk["t"] - 3600.0
                ):
                    bk["late"] = True
                    self.late_stats["late"] += 1
                    if self._r(6, drv).random() < S("late.tap_prob"):
                        self.late_stats["tapped"] += 1
                        eta = self.pause_to[drv] + 60.0 * self._travel(drv, bk["s"])[1]
                        guess = el + (eta - el) * float(
                            np.exp(S("late.tap_eta_sd_log") * self._r(6, drv).standard_normal())
                        )
                        self.nudger.running_late(self, drv, guess + self.start_ts.timestamp())
            self.nudger.late_check(self)
        if self.booking:  # booked drivers come in their window; no-shows release the pair
            for drv, bk in list(self.booking.items()):
                if el > bk["until"]:
                    self._release(drv, False)
                elif (
                    bk["show"]
                    and el >= bk["t"] - 1800.0
                    and on[drv]
                    and self.tow_until[drv] == np.inf
                    and self.next_swap_ok[drv] <= el
                    and soc[drv] <= 90.0
                ):
                    self.next_decide[drv] = el + DECIDE_EVERY_S
                    c = self._candidates(drv, is_open)
                    if bk["s"] not in c:
                        c = [bk["s"]] + c[: N_CAND - 1]
                    self._visit(drv, c, ev, "booked", el)
        dom = (self.now + self.tz).day
        behind = d.min_chaser & (self.visits_month < S("subscription.swaps_per_month") * dom / 30.0)
        thr = d.threshold_soc + np.where(behind, 15.0, 0.0)
        band = thr + 20.0
        cand = np.nonzero(
            on
            & (self.tow_until == np.inf)
            & (soc <= band)
            & (self.next_swap_ok <= el)
            & (self.next_decide <= el)
        )[0]
        if cand.size == 0:
            return
        in_win = S("swaps.preferred_window_start_h") <= h < S("swaps.preferred_window_end_h")
        peak = self._in_peak(h)
        working = self._on_duty()
        for drv in cand:
            drv = int(drv)
            self.next_decide[drv] = el + DECIDE_EVERY_S
            cands = self._candidates(
                drv, expect & ~known if self.closure_aware[drv] or not known.any() else expect
            )
            if not cands:
                if soc[drv] <= thr[drv]:
                    self.v2["blocked_no_open"] += 1
                    self.counters.blocked_by_closure += 1
                    left = (d.shift_start_h[drv] + d.shift_len_h[drv] - h) % 24
                    self.blocked_until[drv] = el + float(left) * 3600.0
                    self._log(drv, "shift_ended", "no station open within reach", soc=soc[drv])
                continue
            km0, min0 = self._travel(drv, cands[0])
            reserve = self._need_soc(drv, km0) + 3.0
            if soc[drv] <= reserve:
                self.v2["forced_safety"] += 1
                self._visit(drv, cands, ev, "safety", el)
                continue
            vot = float(d.vot[drv])
            u = self.k_safety * (thr[drv] - soc[drv]) - min0 * vot
            opt = soc[drv] > thr[drv] or not self._win_topups_only  # v4: noon pref = top-ups
            if d.window_pref[drv] and in_win and opt:
                u += S("choice.window_bonus_rupees")
            if peak and working[drv]:
                u -= S("choice.peak_stop_penalty_rupees")
            if behind[drv]:
                u += 20.0
            bt = self.nudger is not None and bool(self.nudger.best_time(self, drv))
            if bt:  # best-time message: worth more to a willing driver
                u += S("willingness.best_time_bonus_rupees") * float(
                    np.exp(-(self.will_z[drv] + self.disappoint[drv]))
                )
            p_now = 1.0 / (1.0 + np.exp(-u / self.noise))
            if self._r(7, drv).random() < p_now:
                if bt:
                    self.nudge_stats["best_time_follow"] += 1
                why = (
                    "below threshold"
                    if soc[drv] <= d.threshold_soc[drv]
                    else "plan minimum"
                    if behind[drv]
                    else "preferred window"
                    if (d.window_pref[drv] and in_win and opt)
                    else "topping up"
                )
                self._visit(drv, cands, ev, why, el)

    def _choose(self, drv: int, cands: list[int]) -> list[int]:
        """Logit choice over candidate stations: time cost, EWA attraction (ADR 020), noise."""
        vot = float(self.drivers.vot[drv])
        if self._late_shift(drv):  # end-of-day fatigue: detours feel dearer
            vot *= S("life.fatigue_time_mult")
        u = np.array([-self._travel(drv, s)[1] * vot + float(self.ewa_A[drv, s]) for s in cands])
        u = u + self.noise * self._r(8, drv).gumbel(size=u.size)
        order = np.argsort(-u)
        return [cands[i] for i in order]

    def _take(self, s: int, k: int, soc_in: float) -> list[int] | None:
        """k useful packs at s (policy's handout order), or None."""
        inv = self.inventory
        got: list[tuple[int, dict]] = []
        for _ in range(k):
            b = self.policy.pick_handout(self, s)
            if b is None or self.soc[b] < soc_in + self.min_gain:
                break
            grp = next(g for g in (inv.ready[s], inv.charging[s], inv.waiting[s]) if b in g)
            grp.pop(b)
            got.append((b, grp))
        for b, grp in got:  # put back; the caller commits through _do_swap
            grp[b] = None
        return [b for b, _ in got] if len(got) == k else None

    def _bad(self, drv: int, s: int, why: str) -> None:
        drop = S("trust.bad_drop")
        self.trust[drv, s] = max(0.0, float(self.trust[drv, s]) - drop)
        mates = self.cor_mates.get(int(self.drivers.corridor[drv, 0]))
        if mates is not None and mates.size > 1:
            t = self.trust[mates, s]
            self.trust[mates, s] = np.maximum(0.0, t - self.wom * drop)
            self.trust[drv, s] = max(0.0, float(self.trust[drv, s]))
        self._log(drv, "bad_experience", why, station=s)

    def _visit(self, drv: int, cands: list[int], ev: TickEvents, why: str, el: float) -> None:
        d = self.drivers
        order = self._choose(drv, cands) if why not in ("tow",) else cands
        habit = int(d.home[drv])
        k = int(d.packs[drv])
        if self.nudger is not None and why != "tow" and order:
            soc0 = float(self.soc[self.driver_batt[drv]])
            off = self.nudger.propose(
                self, drv, "redirect", {"order": order, "k": k, "soc_in": soc0}
            )
            if off is not None:
                s1 = int(off["target"])
                extra = self._travel(drv, s1)[1] - self._travel(drv, order[0])[1]
                if self._ask(drv, order[0], off, max(extra, 0.0) + 2.0, el):
                    if s1 != order[0]:
                        self._tell_lost(order[0], "redirected", float(k))
                    order = [s1] + [x for x in order if x != s1]
                    self.promise[drv] = (s1, "redirect", float(off["minutes_est"]), extra + 2.0)
                    self.v2["redirects"] = self.v2.get("redirects", 0) + 1
        if self.la_target[drv] >= 0:
            s1 = int(self.la_target[drv])
            self.la_target[drv] = -1
            if el <= self.la_until[drv] and why != "tow":
                off = self.la_off.pop(drv, {})
                true_min = self._travel(drv, s1)[1] - (
                    self._travel(drv, order[0])[1] if order else 0
                )
                order = [s1] + [x for x in order if x != s1]
                est = float(off.get("minutes_est", 0.0))
                self.promise[drv] = (s1, "lookahead", est, max(true_min, 0.0) + 2.0)
                self.v2["lookahead_kept"] = self.v2.get("lookahead_kept", 0) + 1
        bk = self.booking.get(drv)
        own = -1
        if bk is not None and bk["show"] and why != "tow":
            own = int(bk["s"])
            order = [own] + [x for x in order if x != own]
            self.promise[drv] = (own, "booking", 0.0, 0.0)
        if self._pub_hours and why != "tow" and order:  # note 7: published hours on arrival
            order = self._published_order(drv, order, el)
            if not order:
                return
        first = order[0] if order else -1
        inv = self.inventory
        tried = 0
        n_try = len(order[:2])
        ap = drv in self._part_drv  # this trip follows a partial pack (driver minutes)
        self._part_drv.discard(drv)
        # Review H1/T1: a headroom hold means the driver waits at the shop. The sim lets him
        # drive on and come back, so for driver minutes the hold counts as waiting (once,
        # here, whether or not this visit succeeds) and this return trip's travel does not.
        hm0 = self._held_min.pop(drv, None)
        if hm0 is not None:
            self.v2["hold_min"] = self.v2.get("hold_min", 0.0) + hm0
            self.v2["queue_min"] = self.v2.get("queue_min", 0.0) + hm0
        for s in order[:2]:
            tried += 1
            km, mins = self._travel(drv, s)
            self.v2["travel_min"] += mins
            if hm0 is not None:
                self.v2["held_return_min"] = self.v2.get("held_return_min", 0.0) + mins
            if ap:
                self.v2["after_partial_min"] = self.v2.get("after_partial_min", 0.0) + mins
            e = self._need_soc(drv, km)
            for b in (self.driver_batt[drv], self.driver_batt2[drv]):
                if b >= 0:
                    self.soc[b] = max(0.0, float(self.soc[b]) - e)
            self.drv_lat[drv], self.drv_lon[drv] = self.stations.lat[s], self.stations.lon[s]
            b_in = int(self.driver_batt[drv])
            soc_in = float(self.soc[b_in])
            if not self.open_mask()[s]:  # found it shut (lunch, closed day, closure)
                if any(
                    c["station"] == s and c["start"] <= self.now < c["end"] for c in self.closures
                ):
                    self.closure_aware[drv] = True
                self.counters.closure_wasted_trips += 1
                self.v2["wasted_trips"] += 1
                self._bad(drv, s, "station closed")
                self._ewa(drv, s, S("ewa.bad_rupees"))
                self.ripple.hurt(self, drv, s, el)
                continue
            prio = s == own
            tol = self.ripple.tol[drv] * (
                S("life.fatigue_tol_mult") if self._late_shift(drv) else 1.0
            )
            if not prio and tried < n_try and self.ripple.wait_min(s, el) > tol:
                self.ripple.balks += 1  # the queue is too long: try the next shop
                self.ripple.hurt(self, drv, s, el)
                self._log(drv, "left_queue", "queue too long", station=s, soc=soc_in)
                self._tell_lost(s, "redirected", float(k))
                continue
            # a booked pair is set aside only from 30 min before the booked time
            held = sum(b["k"] for b in self.booking.values() if b["s"] == s and el >= b["hold"])
            r = held - (k if prio else 0)
            hidden = []
            if r > 0:  # pairs reserved for booked drivers are not handed to others
                fulls = sorted(
                    (b for b in inv.ready[s] if self.soc[b] >= self.full_soc),
                    key=lambda b: -float(self.soc[b]),
                )[:r]
                for b in fulls:
                    inv.ready[s].pop(b)
                    hidden.append(b)
            outs = self._take(s, k, soc_in)
            pr = self.promise.get(drv)
            if pr is not None and pr[0] == s:
                self.promise.pop(drv)
                ready = sum(1 for b in self.inventory.ready[s] if self.soc[b] >= self.full_soc)
                if ready < k:  # promised packs not ready
                    self.nudge_stats["broken_promises"] += 1
                    self._disappoint(drv, "packs not ready as promised", s)
                    self._bad(drv, s, "promised packs not ready")
                    if self.nudger is not None:
                        self.nudger.broken_promise(self, drv, pr[1], s)
                if pr[3] > 1.5 * pr[2] + 3.0:  # detour longer than stated
                    self.nudge_stats["long_detours"] += 1
                    self._disappoint(drv, "detour longer than stated", s)
            for b in hidden:
                inv.ready[s][b] = None
            lap = self.lapsed.get(drv)
            if lap is not None and (lap[1] < el or lap[0] == s):
                self.lapsed.pop(drv)
            mine = prio or (lap is not None and lap[0] == s and el <= lap[1])
            bad_out = outs is None or min(float(self.soc[b]) for b in outs) < self.full_soc
            early = prio and bk is not None and el < bk["hold"]  # came before his pair was due
            if mine and bad_out and early:
                self.late_stats["came_early_not_ready"] = (
                    self.late_stats.get("came_early_not_ready", 0) + 1
                )
            elif mine and bad_out:
                self.late_stats["broken"] += 1  # he had a reservation; nothing ready
                why_b = (
                    "broken_lapsed"
                    if not prio
                    else "broken_after_handoff"
                    if bk is not None and bk["hold"] != bk["t"] - 2700.0
                    else "broken_on_time"
                )
                self.late_stats[why_b] = self.late_stats.get(why_b, 0) + 1
                if len(self.broken_diag) < 40:
                    self.broken_diag.append(
                        {
                            "h": round(self.local_hour(self.now), 2),
                            "s": int(s),
                            "k": k,
                            "early_min": round((bk["t"] - el) / 60.0, 1) if bk else None,
                            "full": sum(1 for b in inv.ready[s] if self.soc[b] >= self.full_soc),
                            "held": held,
                            "outs": None
                            if outs is None
                            else [round(float(self.soc[b]), 1) for b in outs],
                            "soc_in": round(soc_in, 1),
                        }
                    )
                self._log(drv, "broken_reservation", "arrived, reserved pair not ready", station=s)
            if outs is None:
                self._tell_lost(s, "failed", float(k))
                self._ewa(drv, s, S("ewa.bad_rupees"))
                self.ripple.hurt(self, drv, s, el)
                self._bad(drv, s, "no full pack")
                self.attempts.append((el, s, soc_in, 2))
                continue
            hr_min = float(getattr(self.guardian, "partial_headroom_min", 0.0))
            if (
                hr_min > 0
                and min(float(self.soc[b]) for b in outs) < self.full_soc
                and int(self.offer_waiting[drv]) < 0
            ):  # Session 10 fix 2: Guardian's shop advice "a full pack is minutes away"
                n_full = sum(1 for b in inv.ready[s] if self.soc[b] >= self.full_soc)
                htf = sorted(
                    float(self._htf[int(np.clip(round(float(self.soc[b]) * 10), 0, 1000))])
                    for b in inv.charging[s]
                )
                short = k - n_full
                if 0 < short <= len(htf) and htf[short - 1] * 60.0 <= hr_min:
                    w_min = htf[short - 1] * 60.0
                    self.v2["headroom_waits"] = self.v2.get("headroom_waits", 0) + 1
                    self.v2["headroom_wait_min"] = self.v2.get("headroom_wait_min", 0.0) + w_min
                    self.v2.setdefault("headroom_list", []).append(
                        [round(self.local_hour(self.now), 2), round(w_min, 1)]
                    )
                    self._held_min[drv] = w_min  # added to this driver's next queue wait
                    self.offer_waiting[drv] = s
                    self.next_swap_ok[drv] = el + w_min * 60.0 + 1.0
                    self._log(drv, "waits_for_full", "headroom: full pack soon", station=s)
                    return
            if k == 1 and self.offer.enabled and self.soc[outs[0]] < self.full_soc:
                got = self._partial_offer(drv, s, outs[0], int(self.offer_waiting[drv]) >= 0)
                if got is None:
                    self._log(
                        drv, "waits_for_full", "declined the partial offer", station=s, soc=soc_in
                    )
                    return
                outs = [got]
            self.offer_waiting[drv] = -1
            soc_outs = [float(self.soc[b]) for b in outs]
            if min(soc_outs) < self.full_soc:
                self._diag_partial(drv, s, outs, k, el)
                miss = sum(max(self.full_soc - x, 0.0) for x in soc_outs) / self.full_soc
                self._tell_lost(s, "partial", miss)
            evening = False
            if self.nudger is not None and min(soc_outs) >= self.full_soc:
                off = self.nudger.propose(
                    self, drv, "evening", {"station": s, "k": k, "soc_in": soc_in}
                )
                if off is not None:
                    inv = self.inventory
                    light = [
                        b
                        for b in off["packs"]
                        if any(b in g for g in (inv.ready[s], inv.charging[s], inv.waiting[s]))
                    ]
                    light = light if len(light) == k else None
                    if light is not None:
                        lo = min(float(self.soc[b]) for b in light)
                        gap = (self.full_soc - lo) / max(self.full_soc - soc_in, 1.0)
                        if self._ask(drv, s, off, 10.0 * gap, el):
                            outs, evening = light, True
                            soc_outs = [float(self.soc[b]) for b in outs]
                            self.v2["evening_packs"] = self.v2.get("evening_packs", 0) + k
            self._light_by_choice = evening
            for slot, out in enumerate(outs):
                b_in = int((self.driver_batt if slot == 0 else self.driver_batt2)[drv])
                self._do_swap(drv, s, out, b_in, ev, slot)
                self.returned_at[b_in] += float(self.shops.plugin_delay_s[s])
                self.ret_soc[b_in] = soc_in
            self._light_by_choice = False
            self.next_swap_ok[drv] = el + self.swap_cooldown_s
            self.v2["visits"] += 1
            self.v2["packs_moved"] += k
            self.visits_month[drv] += 1
            poor = min(soc_outs) < LOW_POOR_SOC and not evening
            if poor:
                self.v2["poor_visits"] += 1
                self._bad(drv, s, "poor pack")
            else:
                self.trust[drv, s] = min(1.0, float(self.trust[drv, s]) + S("trust.good_gain"))
            if s != habit and float(self.trust[drv, habit]) < S("trust.prior") - 0.1:
                self.v2["trust_switches"] += 1
            if s == habit:
                self.v2["habit_swaps"] += 1
            wq = self.ripple.serve(s, el, k, prio)
            if hm0 is not None:  # the hold is part of this driver's wait (P90 wait figures)
                self.ripple.waits[-1] += hm0
                h0, s0, w0 = self.ripple.wait_hs[-1]
                self.ripple.wait_hs[-1] = (h0, s0, w0 + hm0)
            self.v2["queue_min"] = self.v2.get("queue_min", 0.0) + wq  # holds counted above
            if ap:
                self.v2["after_partial_min"] = self.v2.get("after_partial_min", 0.0) + wq
            if min(soc_outs) < self.full_soc and not evening:
                self._part_drv.add(drv)
                self.v2["partial_visits"] = self.v2.get("partial_visits", 0) + 1
                if k == 2:  # review U1: partial pair visits, for the per-1,000-pairs metric
                    self.v2["partial_pair_visits"] = self.v2.get("partial_pair_visits", 0) + 1
            good = not poor and wq <= 5.0 and min(soc_outs) >= self.full_soc
            self._ewa(drv, s, S("ewa.good_rupees") if good else S("ewa.partial_rupees"))
            if wq > 5.0 or min(soc_outs) < self.full_soc and not evening:
                self.ripple.hurt(self, drv, s, el)
            left = sum(1 for b in inv.ready[s] if self.soc[b] >= self.full_soc)
            self.ripple.took(self, drv, s, el, s != first or tried > 1, left, k)
            if bk is not None:
                self._release(drv, s == bk["s"], s)
            self.visit_log.append((el, drv, s, soc_in, k, why, int(poor)))
            if self.nudger is not None and hasattr(self.nudger_raw, "visit_done"):
                self.nudger.visit_done(self, drv)  # per-visit offers (calibration v4)
            self._log(drv, "swap", why, station=s, soc=soc_in, value=min(soc_outs))
            return
        if bk is not None:
            self._release(drv, False, order[0] if order else -1)
        self.counters.stranded += 1
        self.v2["stranded_station"] += 1
        self.stranded_hours.append(self.local_hour(self.now))
        self.offer_waiting[drv] = -1
        self.next_swap_ok[drv] = el + self.swap_cooldown_s
        self._log(
            drv,
            "stranded_at_station",
            f"no useful pack at {tried} station(s)",
            station=order[0],
            soc=float(self.soc[self.driver_batt[drv]]),
        )

    def _tell_lost(self, s: int, kind: str, amount: float) -> None:
        """Observable lost demand (seen at the shop or in the app: a failed visit, a partial
        pack, a driver redirected away or leaving the queue), told to the policy if it
        listens (`on_lost_demand`). The policy gets the guarded world view."""
        if getattr(self.guardian, "on_lost_demand", None) is not None:
            self.policy.on_lost_demand(self, int(s), self.now, kind, float(amount))

    def _diag_partial(self, drv: int, s: int, outs: list[int], k: int, el: float) -> None:
        """Evaluation only (ground truth): why was this handout partial?
        d stock-out: fewer than k packs at s could be full even if every one had been put
          on charge the moment it came back (baseline with the same stock);
        b pair split: one pack of the pair full, its partner not;
        a planned too late: the partial pack was charging or queued to start later;
        c reserve: the plan did not schedule the pack at all (reserve too small)."""
        inv = self.inventory
        packs = [*inv.ready[s], *inv.charging[s], *inv.waiting[s]]
        htf = self._htf
        could = sum(
            1
            for b in packs
            if self.soc[b] >= self.full_soc
            or el - self.returned_at[b]
            >= 3600.0 * htf[int(np.clip(round(self.ret_soc[b] * 10), 0, 1000))]
        )
        full = [self.soc[b] >= self.full_soc for b in outs]
        bad = [b for b, f in zip(outs, full, strict=True) if not f]
        on_ch = [float(self.soc[b]) for b in inv.charging[s]]
        top = max(on_ch) if on_ch else None
        self.v2.setdefault("partial_charger", []).append(  # diagnosis: nearest-to-full pack
            [
                round(self.local_hour(self.now), 2),
                None if top is None else round(top, 1),
                None
                if top is None
                else round(60.0 * float(htf[int(np.clip(round(top * 10), 0, 1000))]), 1),
            ]
        )
        g = self.guardian
        queued = {b for _, b in getattr(g, "_queue", {}).get(s, [])}
        if could < k:
            cause = "d"
        elif k == 2 and any(full):
            cause = "b"
        elif any(b in inv.charging[s] or b in queued for b in bad):
            cause = "a"
        else:
            cause = "c"
        ps = g.pair_share(s) if hasattr(g, "pair_share") and hasattr(g, "_packs_seen") else None
        self.partial_diag.append(
            {
                "t": el,
                "station": s,
                "hour": int(self.local_hour(self.now)),
                "k": k,
                "cause": cause,
                "pair_share_est": ps,
            }
        )

    def _accepts_offer(self, drv: int, off: dict[str, Any], p_acc: float) -> bool:
        """The driver's own logit: coins vs the extra visit a partial pack means, scaled by
        the hidden rigidity (Guardian's estimate p_acc is not used)."""
        d = self.drivers
        b_in = int(self.driver_batt[drv])
        gap = (self.full_soc - float(off["soc"])) / max(self.full_soc - float(self.soc[b_in]), 1.0)
        cost = float(d.rigidity[drv]) * float(d.vot[drv]) * 10.0 * gap
        u = self.offer.coins * S("economics.coin_value_rupees") - cost
        ok = bool(self._r(9, drv).random() < 1.0 / (1.0 + np.exp(-u / self.noise)))
        self._log(
            drv,
            "offer_accepted" if ok else "offer_ignored",
            "partial pack offer",
            soc=float(off["soc"]),
            value=float(self.offer.coins),
        )
        return ok

    # ------------------------------------------------------------------ outputs

    def answer_key_v2(self) -> dict[str, Any]:
        return {"fraud_shops": [self.station_ids[i] for i in np.nonzero(self.shops.fraud)[0]]}


def make_world_v2(
    city: str, sim_cfg, params, policy, start: datetime, n: int, seed: int, story: bool = True
) -> WorldV2:
    return WorldV2(city, sim_cfg, params, policy, start, n, seed, story)


__all__ = ["WorldV2", "make_world_v2", "ids", "ERICK"]
