"""Nudge engine (B2 + B3): learns each driver's price from his yes/no answers.

Called by the simulator through the hidden-truth guard (it receives a WorldView), and
usable the same way by the live engine. Reads only: the registered station, swap records
(`on_swap`), pack charge from telemetry, station stock and positions, and its own offer
log. Modes: "learn" (Thompson sampling on a per-driver price belief, ADR 013) and "naive"
(one fixed offer for everyone, no learning; the B5 reference).
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np

from bg.common.config import Params
from bg.learn.belief import PriceBelief
from bg.learn.coins import CoinBook, CoinRates
from bg.learn.toolkit import Guardrails, reserve_ok


def _km(lat1, lon1, lat2, lon2) -> np.ndarray:
    return np.hypot(np.subtract(lat1, lat2), np.subtract(lon1, lon2) * 0.877) * 111.0


class NudgeEngine:
    def __init__(self, params: Params, mode: str = "learn", seed: int = 0) -> None:
        assert mode in ("learn", "naive", "perfect")
        p = params
        self.p, self.mode = p, mode
        self.rates = CoinRates.from_params(p)
        self.guard = Guardrails.from_params(p)
        self.book = CoinBook(self.rates, seed)
        self.rng = np.random.default_rng((seed, 1313))
        self.p_target = float(p("nudge.p_target"))
        self.explore_sd = float(p("nudge.explore_sd_log"))
        self.naive_coins = int(p("nudge.naive_coins"))
        self.redirect_km = float(p("nudge.redirect_max_km"))
        self.circ = float(p("nudge.road_circuity"))
        self.kmh = (float(p("nudge.speed_erickshaw_kmh")), float(p("nudge.speed_2w_kmh")))
        self.pct_km = (float(p("nudge.pct_per_km_erickshaw")), float(p("nudge.pct_per_km_2w")))
        self.min_per_range = float(p("nudge.minutes_per_lost_range"))
        self.evening_from = float(p("nudge.evening_from_hour"))
        self.evening_min_soc = float(p("nudge.evening_min_soc"))
        self.evening_default_need = float(p("nudge.evening_default_need_pct"))
        self.value = {
            "redirect": float(p("nudge.value_redirect_rupees")),
            "evening": float(p("nudge.value_evening_rupees_per_pack")),
        }
        self.value["lookahead"] = self.value["redirect"]
        self.budget = float(p("nudge.start_budget_rupees"))
        self.evening_on = float(p("nudge.evening_budget_share")) > 0
        self.grouped = bool(p("nudge.grouped_prior"))
        self.lam = float(p("nudge.forget_per_day"))
        self.sd_within = float(p("nudge.group_sd_within"))
        self.la_from_h, self.la_to_h = 0.5, 3.0  # look-ahead: expected arrival window
        self.planner: Any = None  # the charging planner (Guardian): forecasts and arrivals
        self.truth_price: Any = None  # perfect-knowledge reference only (B5), set by harness
        self.broken: list[dict[str, Any]] = []  # promises not kept (packs not ready)
        self.best_time_sent = 0
        self._margin: np.ndarray | None = None
        self._margin50: np.ndarray | None = None
        self._busy = None
        self.ready_for = False
        self.log: list[dict[str, Any]] = []
        self.skips: dict[str, int] = defaultdict(int)  # why no offer was made
        self.daily: list[dict[str, np.ndarray]] = []

    # -------------------------------------------------------------- setup and records

    def _setup(self, world: Any) -> None:
        n = int(world.drivers.n)
        p = self.p
        prior = np.log(float(p("nudge.prior_rupees_per_min")) * self.rates.redeem_per_rupee)
        self.belief = PriceBelief(
            n,
            prior,
            float(p("nudge.prior_sd_log")),
            self.rates.driver_rupees_per_coin,
            float(p("nudge.noise_rupees")),
        )
        self.seg = np.asarray(world.drivers.segment).astype(np.int64)
        self.offers_today = np.zeros(n, dtype=np.int32)
        self.last_hour: dict[int, dict[int, float]] = defaultdict(dict)  # drv -> day -> hour
        self.last_out = np.full(n, np.nan)
        self.last_day = np.full(n, -1)
        self.usage: dict[int, list[float]] = defaultdict(list)
        self.day0 = self._day(world)
        self.today = self.day0
        self._visit_t = np.full(n, -1.0)
        self.home = np.asarray(world.drivers.home).astype(np.int64)
        self._prev_vsoc = np.full(n, np.nan)
        self._first_h: dict[int, list[float]] = defaultdict(list)
        self._started_today = np.zeros(n, dtype=bool)
        self.group = self.seg * 10000 + self.home * 10 + 1  # until shifts are learned
        self.la_today = np.zeros(n, dtype=bool)
        self.bt_today = np.zeros(n, dtype=bool)
        self.ready_for = True

    def _day(self, world: Any) -> int:
        return int((world.now + world.tz).toordinal())

    def week(self, world: Any) -> int:
        return (self._day(world) - self.day0) // 7

    def on_swap(self, world, station, now, driver=None, soc_in=None, b_in=None) -> None:
        if not self.ready_for:
            self._setup(world)
        if driver is None:
            return
        d = int(driver)
        day = self._day(world)
        self.last_hour[d][day] = world.local_hour(now)
        self.last_day[d] = day
        self.last_out[d] = float(world.soc[world.driver_batt[d]])
        t = now.timestamp()
        if t != self._visit_t[d]:  # once per visit (a pair is two swap records)
            self._visit_t[d] = t
            price = float(self.p("coins.later_swap_rupees"))
            self.book.redeem_at_swap(d, price)

    def hourly(self, world: Any) -> None:
        if not self.ready_for:
            self._setup(world)
        day = self._day(world)
        if day != self.today:
            self._snapshot()
            self.offers_today[:] = 0
            self.la_today[:] = False
            self.bt_today[:] = False
            self._started_today[:] = False
            self.today = day
            if self.mode == "learn":
                self.belief.forget(self.lam)
                if self.grouped:
                    self._regroup()
                    self.belief.set_group_priors(self.group, self.sd_within)
        h_now = world.local_hour(world.now)
        vsoc = np.asarray(world.soc[world.driver_batt], float)
        moving = (self._prev_vsoc - vsoc) > 1.0  # telemetry: the vehicle is being driven
        first = moving & ~self._started_today
        for d in np.nonzero(first)[0]:
            self._first_h[int(d)].append(h_now)
        self._started_today |= moving
        self._prev_vsoc = vsoc
        self._lookahead(world, vsoc)
        if int(world.local_hour(world.now)) == 23:  # parked for the night: ride-home usage
            for d in np.nonzero(self.last_day == day)[0]:
                u = self.last_out[d] - float(world.soc[world.driver_batt[d]])
                if np.isfinite(u) and u >= 0:
                    self.usage[int(d)].append(u)
            self.last_day[self.last_day == day] = -1

    def _regroup(self) -> None:
        """Groups: vehicle type x shift (early / mid / late start, from telemetry) x
        registered station (the operator's proxy for the home corridor)."""
        sh = np.array(
            [
                np.median(self._first_h[d]) if self._first_h.get(d) else 8.0
                for d in range(self.seg.size)
            ]
        )
        bucket = np.digitize(sh, [7.0, 9.0])
        self.group = self.seg * 10000 + self.home * 10 + bucket

    def _margins(self, world: Any, vsoc: np.ndarray) -> np.ndarray | None:
        """Packs to spare per station by the end of each of the next 4 hours: full now +
        charging packs done by then - P90 of forecast demand (planner's forecast)."""
        pl = self.planner
        if pl is None or not getattr(pl, "_active", False):
            return None
        prof = pl.fc.hourly(world.local_hour(world.now), 4, vsoc)
        inv = world.inventory
        n_s = prof.shape[0]
        sup = np.zeros((n_s, 4))
        for s in range(n_s):
            done = np.array([pl.cfg.hours_to_full(float(world.soc[b])) for b in inv.charging[s]])
            for j in range(4):
                sup[s, j] = len(inv.ready[s]) + int((done <= j + 1).sum())
        cum = np.cumsum(prof, axis=1)
        cfg = pl.cfg
        p90 = cum + 1.2816 * np.sqrt(cfg.phi * cum + cfg.phi0)
        self._margin50 = sup - cum  # packs to spare if demand comes in as expected
        return sup - p90  # short = could run out if demand comes in at its P90

    def _lookahead(self, world: Any, vsoc: np.ndarray) -> None:
        """Look-ahead redirect: the driver's likely station is forecast short at his
        expected arrival (T1 live arrivals); offer a nearby station whose forecast says the
        packs will be ready then (the promise)."""
        self._margin = self._margins(world, vsoc)
        if self._margin is None:
            return
        pl = self.planner
        _, live, ratio = pl.fc.arrivals(vsoc)
        self._busy = ratio
        st = world.stations
        open_ = world.open_mask()
        h_now = world.local_hour(world.now)
        for d in np.nonzero(np.isfinite(live) & (live >= self.la_from_h) & (live <= self.la_to_h))[
            0
        ]:
            d = int(d)
            if self.la_today[d] or self.offers_today[d] >= self.guard.max_per_day:
                continue
            s0 = int(pl.fc.station[d])
            k = 2 if self.seg[d] == 0 else 1
            j = min(int(live[d]), 3)
            if self._margin[s0, j] >= k:
                continue
            hod = (h_now + live[d]) % 24
            dist0 = _km(st.lat[s0], st.lon[s0], st.lat, st.lon)
            ok = [
                s
                for s in np.argsort(dist0)
                if s != s0
                and dist0[s] <= self.redirect_km
                and open_[s]
                and world.open_h[s] <= hod < world.close_h[s]
                and self._margin50[s, j] >= k + 1
            ]
            if not ok:
                self._skip("lookahead: no station with packs ready then")
                continue
            s1 = int(ok[0])
            here = _km(world.drv_lat[d], world.drv_lon[d], st.lat[[s0, s1]], st.lon[[s0, s1]])
            km1 = float(here[1]) * self.circ
            seg = int(self.seg[d])
            soc = float(vsoc[d])
            if not reserve_ok(soc, self.pct_km[seg], km1, self.guard.reserve_pct):
                self._skip("lookahead: reserve")
                continue
            minutes = max(float(here[1] - here[0]) * self.circ, 0.3) / self.kmh[seg] * 60.0 + 2.0
            sw = pl.fc.swap_soc[d]  # anti-farming: judged at the swap, not now
            soc_at_swap = float(sw) if np.isfinite(sw) else float(pl.fc.fleet_swap_soc)
            off = self._make(
                world,
                d,
                "lookahead",
                minutes,
                soc_at_swap,
                soc - self.pct_km[seg] * km1,
                k,
                {"target": s1, "eta_h": float(live[d])},
            )
            if off is None:
                continue
            self.la_today[d] = True
            ok_ = world._lookahead_ask(d, s1, off)
            self.result(world, d, off, ok_)

    def best_time(self, world: Any, drv: int) -> bool:
        """Best-time suggestion (a message, no coins): his station is quiet now and forecast
        short around his expected swap, so swapping now helps."""
        if self._margin is None or self.bt_today[drv]:
            return False
        s0 = int(self.planner.fc.station[drv])
        k = 2 if self.seg[drv] == 0 else 1
        full = float(world.full_soc)
        ready = sum(1 for b in world.inventory.ready[s0] if world.soc[b] >= full)
        if ready >= k + 2 and self._margin[s0, 1] < k:
            self.bt_today[drv] = True
            self.best_time_sent += 1
            return True
        return False

    def broken_promise(self, world: Any, drv: int, kind: str, station: int) -> None:
        self.broken.append(
            {
                "day": self._day(world) - self.day0,
                "driver": int(drv),
                "kind": kind,
                "station": int(station),
            }
        )

    def _snapshot(self) -> None:
        b = self.belief
        post = b.post_all()
        c = np.cumsum(post, axis=1)
        q = lambda x: b.theta[np.minimum((c < x).sum(axis=1), len(b.theta) - 1)]  # noqa: E731
        self.daily.append(
            {
                "day": self.today - self.day0,
                "q05": q(0.05),
                "q50": q(0.5),
                "q95": q(0.95),
                "n_obs": b.n_obs.copy(),
            }
        )

    # -------------------------------------------------------------- offers

    def _typical_last_hour(self, d: int) -> float | None:
        hs = [h for day, h in self.last_hour[d].items() if day < self.today]
        return float(np.median(hs)) if len(hs) >= 3 else None

    def _coins(self, d: int, minutes: float, kind: str = "") -> tuple[int, bool]:
        if self.mode == "naive":
            return self.naive_coins, False
        if self.mode == "perfect":  # reads the hidden price: a ceiling for B5 only
            th = float(self.truth_price(d, kind))
            return max(self.belief.coins_for(th, minutes, self.p_target), 1), False
        testing = self.belief.sd_log(d) > self.explore_sd
        th = self.belief.sample(d, self.rng)  # Thompson: explore while uncertain
        return max(self.belief.coins_for(th, minutes, self.p_target), 1), testing

    def _skip(self, why: str) -> None:
        self.skips[why] += 1
        return None

    def propose(self, world: Any, drv: int, kind: str, ctx: dict) -> dict | None:
        if not self.ready_for:
            self._setup(world)
        d = int(drv)
        seg = int(self.seg[d])
        soc = float(ctx["soc_in"])
        k = int(ctx["k"])
        full = float(world.full_soc)
        if kind == "redirect":
            s0 = int(ctx["order"][0])
            inv = world.inventory
            if sum(1 for b in inv.ready[s0] if world.soc[b] >= full) >= k:
                return self._skip("redirect: full packs here")
            st = world.stations
            open_ = world.open_mask()
            dist0 = _km(st.lat[s0], st.lon[s0], st.lat, st.lon)
            ok = [
                s
                for s in np.argsort(dist0)
                if s != s0
                and dist0[s] <= self.redirect_km
                and open_[s]
                and sum(1 for b in inv.ready[s] if world.soc[b] >= full) >= k + 1
            ]
            if not ok:
                return self._skip("redirect: no nearby station with stock")
            s1 = int(ok[0])
            here = _km(world.drv_lat[d], world.drv_lon[d], st.lat[[s0, s1]], st.lon[[s0, s1]])
            km1 = float(here[1]) * self.circ
            if not reserve_ok(soc, self.pct_km[seg], km1, self.guard.reserve_pct):
                return self._skip("redirect: reserve")
            minutes = max(float(here[1] - here[0]) * self.circ, 0.3) / self.kmh[seg] * 60.0 + 2.0
            plan = {"target": s1}
            soc_after = soc - self.pct_km[seg] * km1
        elif kind == "evening":
            if not self.evening_on:
                return None
            h = world.local_hour(world.now)
            last = self._typical_last_hour(d)
            if h < self.evening_from:
                return None
            if last is None or h < last - 1.0:
                return self._skip("evening: not his last swap (or < 3 days known)")
            u = self.usage.get(d, [])
            need = float(np.percentile(u, 90)) if len(u) >= 2 else self.evening_default_need
            target = max(need + self.guard.reserve_pct + 5.0, self.evening_min_soc)
            if target > full - 10.0:
                return self._skip("evening: ride home needs a full pack")
            s = int(ctx["station"])
            inv = world.inventory
            light = sorted(
                (
                    b
                    for g in (inv.charging[s], inv.waiting[s], inv.ready[s])
                    for b in g
                    if target <= world.soc[b] < full - 5.0
                ),
                key=lambda b: float(world.soc[b]),
            )[:k]
            if len(light) < k:
                return self._skip("evening: no lighter packs on the shelf")
            lo = min(float(world.soc[b]) for b in light)  # the offer names the packs
            gap = (full - lo) / max(full - soc, 1.0)
            minutes = self.min_per_range * gap
            plan = {"target_soc": target, "packs": [int(b) for b in light]}
            soc_after = lo - need
        else:
            raise ValueError(kind)
        return self._make(world, d, kind, minutes, soc, soc_after, k, plan)

    def _make(self, world, d, kind, minutes, soc, soc_after, k, plan) -> dict | None:
        coins, testing = self._coins(d, minutes, kind)
        value = self.value[kind] * (k if kind == "evening" else 1)
        cost = self.rates.company_rupees_per_coin
        if not testing and coins * cost > value:
            return self._skip(f"{kind}: not worth it at his price")
        ok_, why = self.guard.check(
            coins, int(self.offers_today[d]), soc, soc_after, self.budget, cost
        )
        if not ok_:
            return self._skip(f"{kind}: guardrail - {why}")
        self.offers_today[d] += 1
        self.book.offered(d)
        ratio = float(self._busy[d]) if self._busy is not None else float("nan")
        return {
            "kind": kind,
            "coins": int(coins),
            "minutes_est": float(minutes),
            "testing": bool(testing),
            "value_rupees": float(value),
            "drain_ratio": ratio if np.isfinite(ratio) else 1.0,
            "group": int(self.group[d]),
            **plan,
        }

    def result(self, world: Any, drv: int, offer: dict, accepted: bool) -> None:
        d = int(drv)
        if self.mode == "learn":
            self.belief.update(d, offer["coins"], offer["minutes_est"], accepted)
        cost = offer["coins"] * self.rates.company_rupees_per_coin
        if accepted:
            val = (
                {"stranding_avoided": 1.0, "minutes_saved": 10.0}
                if offer["kind"] in ("redirect", "lookahead")
                else {"wear_avoided_rupees": offer["value_rupees"]}
            )
            self.book.earn(d, offer["coins"], offer["testing"], self.week(world), val)
            self.budget += offer["value_rupees"] - cost
        self.log.append(
            {
                "t": world.now.timestamp(),
                "day": self._day(world) - self.day0,
                "driver": d,
                "kind": offer["kind"],
                "coins": offer["coins"],
                "minutes_est": round(offer["minutes_est"], 2),
                "testing": offer["testing"],
                "accepted": bool(accepted),
                "hour": round(world.local_hour(world.now), 2),
                "segment": int(self.seg[d]),
                "drain_ratio": round(offer.get("drain_ratio", 1.0), 3),
                "group": offer.get("group", -1),
            }
        )

    def summary(self) -> dict:
        n = len(self.log)
        acc = sum(o["accepted"] for o in self.log)
        return {
            "mode": self.mode,
            "offers": n,
            "accepted": acc,
            "by_kind": {
                k: sum(1 for o in self.log if o["kind"] == k)
                for k in ("redirect", "lookahead", "evening")
            },
            "broken_promises": len(self.broken),
            "best_time_sent": self.best_time_sent,
            "coins_issued": sum(o["coins"] for o in self.log if o["accepted"]),
            "testing_coins_by_week": self.book.testing_by_week(),
            "company_cost_rupees": round(self.book.company_cost_rupees(), 1),
            "budget_left_rupees": round(self.budget, 1),
            "skips": dict(sorted(self.skips.items(), key=lambda kv: -kv[1])),
        }
