"""Nudge engine (B2 + B3): learns each driver's price from his yes/no answers.

Called by the simulator through the hidden-truth guard (it receives a WorldView), and
usable the same way by the live engine. Reads only: the registered station, swap records
(`on_swap`), pack charge from telemetry, station stock and positions, and its own offer
log, and the public traffic pattern when available. Modes: "learn" (Thompson sampling
on a per-driver price belief, ADR 013) and "naive"
(one fixed offer for everyone, no learning; the B5 reference).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from bg.common.config import Params
from bg.learn.belief import PriceBelief
from bg.learn.coins import CoinBook, CoinRates
from bg.learn.redirect_outcomes import LookaheadOutcomes
from bg.learn.toolkit import Guardrails, reserve_ok

# Pack hold timings follow the published booking and handoff rules in ADR 018.
BOOKING_HOLD_LEAD_S = 45 * 60
HANDOFF_HOLD_LEAD_S = 10 * 60
LOOKAHEAD_EXPIRY_GRACE_H = 2.0  # matches the look-ahead offer validity rule


@dataclass(frozen=True)
class _SwapBooking:
    station: int
    eta: float
    packs: int
    coins: int
    hold_from: float

    @classmethod
    def scheduled(cls, station: int, eta: float, packs: int, coins: int) -> _SwapBooking:
        return cls(station, eta, packs, coins, eta - BOOKING_HOLD_LEAD_S)


def _zero_pair() -> list[int]:  # picklable defaultdict factory (snapshots)
    return [0, 0]


def _posted_open(world: Any, station: int, hour: float) -> bool:
    start, end = world.open_h[station], world.close_h[station]
    if start > end:
        return hour >= start or hour < end
    return start <= hour < end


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
        self.public_traffic: Any = None  # optional public timetable supplied by the caller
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
        self.value["booking"] = float(p("nudge.value_booking_rupees"))
        self.value["slot"] = self.value["booking"]
        self.habits = bool(float(p("nudge.habits")))
        self.hassle = float(p("nudge.booking_hassle_min"))
        self.slot_after = int(p("nudge.slot_after_kept"))
        self.budget = float(p("nudge.start_budget_rupees"))
        self.evening_on = float(p("nudge.evening_budget_share")) > 0
        self.grouped = bool(p("nudge.grouped_prior"))
        self.lam = float(p("nudge.forget_per_day"))
        self.sd_within = float(p("nudge.group_sd_within"))
        self.rw = {  # ADR 021 weighted routing
            k: float(p(f"nudge.route_{k}"))
            for k in ("queue_rupees_per_min", "trust_rupees", "strain_rupees", "wear_rupees")
        }
        self.hand_min = float(p("nudge.route_handover_min"))
        self.price_min = float(p("nudge.prior_rupees_per_min"))
        self.taper = (float(p("nudge.taper_per_kept")), float(p("nudge.taper_floor")))
        self.late_stop = float(p("nudge.late_stop_min")) * 60.0
        self.late_p50 = float(p("nudge.late_stop_p50_min")) * 60.0
        self.route_n = 0
        self.route_far = 0
        self.late_eta: dict[int, float] = {}
        self.late_seen: dict[int, float] = {}  # drv -> booked time already decided
        self.stop_hours: dict[int, list[float]] = defaultdict(list)  # his usual stops
        self.checked: set[int] = set()  # bookings given the 45-min readiness check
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
        self.lookahead_outcomes = LookaheadOutcomes()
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
        # habits (Session 8): Guardian's own records of bookings and slots
        self.bk: dict[int, _SwapBooking] = {}
        self.bk_today = np.zeros(n, dtype=bool)
        self.rel_a = np.full(n, 4.0)  # observed reliability, Beta(4, 1) prior
        self.rel_b = np.full(n, 1.0)
        self.kept: dict[int, list[tuple[int, float]]] = defaultdict(list)  # (station, hour)
        self.slots: dict[int, tuple[int, float, int]] = {}  # drv -> (s, hour, day0)
        self.slot_offer_day = np.full(n, -99)
        self.slot_in = np.zeros(n)
        self.slot_all = np.zeros(n)
        self.day_sw: dict[int, list[int]] = defaultdict(_zero_pair)  # day -> [all, in slot]
        self.coins_week: dict[int, int] = defaultdict(int)
        self.hab = defaultdict(int)  # counters
        self._prev_pos = (
            np.asarray(world.drv_lat, float).copy(),
            np.asarray(world.drv_lon, float).copy(),
        )
        self._head = (np.zeros(n), np.zeros(n))
        self.traffic = np.zeros(int(world.stations.n))
        self.rate = np.zeros(int(world.stations.n))  # visits in the last hour (EWMA)
        self.bad_seen = np.zeros((n, int(world.stations.n)), dtype=np.int16)
        self._lc_pos = (np.zeros(n), np.zeros(n))
        self._lc_soc = np.zeros(n)
        self._still_since = np.full(n, np.nan)
        self.ready_for = True

    def visit_done(self, world: Any, d: int) -> None:
        """Calibration v4: offers, bookings and look-aheads work per visit, not per day. After
        a driver's swap his per-visit flags and offer count reset; coins stay capped per
        offer and are tracked per week."""
        self.la_today[d] = False
        self.bk_today[d] = False
        self.bt_today[d] = False
        self.offers_today[d] = 0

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
            self.lookahead_outcomes.observe_swap(d, int(station), t)
            self.traffic[int(station)] += 1.0
            self.rate[int(station)] += 1.0
            if float(world.soc[world.driver_batt[d]]) < float(world.full_soc):
                self.bad_seen[d, int(station)] += 1  # a partial handout, in the swap record
            rel = day - self.day0
            self.day_sw[rel][0] += 1
            sl = self.slots.get(d)
            if sl is not None:
                hod = world.local_hour(now)
                inside = int(station) == sl[0] and abs((hod - sl[1] + 12) % 24 - 12) <= 0.75
                self.slot_all[d] += 1
                self.slot_in[d] += inside
                self.day_sw[rel][1] += int(inside)
            price = float(self.p("coins.later_swap_rupees"))
            self.book.redeem_at_swap(d, price)

    def hourly(self, world: Any) -> None:
        if not self.ready_for:
            self._setup(world)
        self.lookahead_outcomes.expire(world.now.timestamp())
        day = self._day(world)
        if day != self.today:
            self._snapshot()
            self.offers_today[:] = 0
            self.la_today[:] = False
            self.bt_today[:] = False
            self.bk_today[:] = False
            self.traffic *= 0.5
            self._started_today[:] = False
            self.today = day
            if self.mode == "learn":
                self.belief.forget(self.lam)
                if self.grouped:
                    self._regroup()
                    self.belief.set_group_priors(self.group, self.sd_within)
        h_now = world.local_hour(world.now)
        self.rate *= 0.5  # about the last hour's visits
        vsoc = np.asarray(world.soc[world.driver_batt], float)
        moving = (self._prev_vsoc - vsoc) > 1.0  # telemetry: the vehicle is being driven
        first = moving & ~self._started_today
        for d in np.nonzero(first)[0]:
            self._first_h[int(d)].append(h_now)
        self._started_today |= moving
        self._prev_vsoc = vsoc
        self._lookahead(world, vsoc)
        if self.habits:
            self._heading(world)
            self._bookings(world, vsoc)
            self._firm(world)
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
        now = world.now.timestamp()
        committed = self._committed_now(now, self._margin.shape)
        for d in np.nonzero(np.isfinite(live) & (live >= self.la_from_h) & (live <= self.la_to_h))[
            0
        ]:
            d = int(d)
            if (
                d in self.bk
                or self.la_today[d]
                or self.lookahead_outcomes.has_pending(d)
                or self.offers_today[d] >= self.guard.max_per_day
            ):
                continue
            s0 = int(pl.fc.station[d])
            k = 2 if self.seg[d] == 0 else 1
            j = min(int(live[d]), 3)
            if self._margin[s0, j] - committed[s0, j] >= k:
                continue
            hod = (h_now + live[d]) % 24
            dist0 = _km(st.lat[s0], st.lon[s0], st.lat, st.lon)
            ok = [
                s
                for s in np.argsort(dist0)
                if s != s0
                and dist0[s] <= self.redirect_km
                and open_[s]
                and _posted_open(world, s, hod)
                and self._margin50[s, j] - committed[s, j] >= k + 1
            ]
            if not ok:
                self._skip("lookahead: no station with packs ready then")
                continue
            soc = float(vsoc[d])
            road_km = self._road_km(world, d)
            ok = self._reachable(d, ok, soc, road_km)
            if not ok:
                self._skip("lookahead: reserve")
                continue
            min_per_km = self._minutes_per_km(world, d)
            s1 = self._route(world, d, s0, ok, j, k, road_km * min_per_km, firm=committed)
            minutes = max(float(road_km[s1] - road_km[s0]), 0.3) * min_per_km + 2.0
            sw = pl.fc.swap_soc[d]  # anti-farming: judged at the swap, not now
            soc_at_swap = float(sw) if np.isfinite(sw) else float(pl.fc.fleet_swap_soc)
            off = self._make(
                world,
                d,
                "lookahead",
                minutes,
                soc_at_swap,
                soc - self.pct_km[int(self.seg[d])] * float(road_km[s1]),
                k,
                {"target": s1, "eta_h": float(live[d]), "distance_km": float(road_km[s1])},
            )
            if off is None:
                continue
            self.la_today[d] = True
            if world._lookahead_ask(d, s1, off):  # result records the reply and pending arrival
                committed[s1, j:] += k

    # -------------------------------------------------------------- routing and habits

    def _road_km(self, world: Any, d: int) -> np.ndarray:
        st = world.stations
        return _km(world.drv_lat[d], world.drv_lon[d], st.lat, st.lon) * self.circ

    def _minutes_per_km(self, world: Any, d: int) -> float:
        factor = 1.0
        if self.public_traffic is not None:
            factor = self.public_traffic.factor_utc(world.now, world.tz)
        return 60.0 / (self.kmh[int(self.seg[d])] * factor)

    def _reachable(
        self, d: int, candidates: list[int], soc: float, road_km: np.ndarray
    ) -> list[int]:
        drain = self.pct_km[int(self.seg[d])]
        return [
            s
            for s in candidates
            if reserve_ok(soc, drain, float(road_km[s]), self.guard.reserve_pct)
        ]

    def _route(self, world, d, s0, cands, j, k, travel_min, firm=None, ahead=None) -> int:
        """ADR 021: the shop with the lowest total cost, not the nearest. Cost (INR) =
        detour minutes x price + expected queue + trust penalty + strain + wear + coins."""
        full = float(world.full_soc)
        best, bc = -1, np.inf
        for s in cands:
            s = int(s)
            det = max(float(travel_min[s] - travel_min[s0]), 0.0)
            rho = min(self.rate[s] * self.hand_min / 60.0, 0.9)
            queue = self.hand_min / 2.0 * rho / (1.0 - rho)
            if self._margin50 is not None:
                m = float(self._margin50[s, j]) - (0.0 if firm is None else float(firm[s, j]))
            else:
                m = sum(1 for b in world.inventory.ready[s] if world.soc[b] >= full) - k
            c = det * self.price_min * (1.0 + self.rates.company_rupees_per_coin)
            c += queue * self.rw["queue_rupees_per_min"]
            c += self.rw["trust_rupees"] * float(self.bad_seen[d, s])
            c += self.rw["strain_rupees"] * max(0.0, k + 1 - m)
            c -= self.rw["wear_rupees"] * float(np.clip(m - (k + 1), -3.0, 3.0))
            if ahead is not None and not ahead[s]:
                c += 3.0 * self.price_min
            if c < bc:
                best, bc = s, c
        if best >= 0:
            self.route_n += 1
            near = min((int(s) for s in cands), key=lambda s: travel_min[s])
            self.route_far += int(best != near)
        return best

    def running_late(self, world: Any, drv: int, eta_epoch: float) -> None:
        """The driver tapped 'running late' (or said it): his own ETA."""
        self.late_eta[int(drv)] = float(eta_epoch)

    def late_check(self, world: Any) -> None:
        """ADR 018: every 10 min. A booked driver is late if he tapped, or is stopped
        mid-shift (GPS still, charge not falling). New arrival P10/P50; his pair goes to
        the next customer only if a replacement can be full before his P10."""
        if not self.ready_for or not self.bk:
            return
        now = world.now.timestamp()
        lat, lon = np.asarray(world.drv_lat, float), np.asarray(world.drv_lon, float)
        vsoc = np.asarray(world.soc[world.driver_batt], float)
        still = (lat == self._lc_pos[0]) & (lon == self._lc_pos[1]) & (vsoc >= self._lc_soc - 0.01)
        new_still = np.where(
            still, np.where(np.isnan(self._still_since), now, self._still_since), np.nan
        )
        # learn each driver's usual mid-shift stop (his break) from the stops we see
        h_now = world.local_hour(world.now)
        dur = now - new_still
        long_ = (dur >= self.late_stop) & (dur - 600.0 < self.late_stop)  # crossed just now
        for d in np.nonzero(long_ & self._started_today)[0]:
            self.stop_hours[int(d)].append((h_now - dur[d] / 3600.0) % 24)
        self._still_since = new_still
        self._lc_pos, self._lc_soc = (lat.copy(), lon.copy()), vsoc.copy()
        st = world.stations
        inv = world.inventory
        hf = self.planner.cfg.hours_to_full if self.planner is not None else None
        for d, booked in list(self.bk.items()):
            if hf is not None and d not in self.checked and 0.0 <= booked.eta - now <= 3600.0:
                self.checked.add(d)
                self._ready_check(world, d, booked, hf, now)
                booked = self.bk[d]
            s, t, k = booked.station, booked.eta, booked.packs
            if self.late_seen.get(d) == t or t - now > BOOKING_HOLD_LEAD_S or now > t + 1200.0:
                continue
            seg = int(self.seg[d])
            km = float(_km(lat[d], lon[d], st.lat[s], st.lon[s])) * self.circ
            travel = km / self.kmh[seg] * 3600.0
            tap = d in self.late_eta
            if tap:
                p50 = self.late_eta.pop(d)
                p10 = now + (p50 - now) * float(np.exp(-1.2816 * 0.3))
            elif (
                np.isfinite(self._still_since[d])
                and now - self._still_since[d] >= self.late_stop
                and not self._usual_stop(d, h_now - (now - self._still_since[d]) / 3600.0)
            ):
                rem = max(self.late_p50 - (now - self._still_since[d]), 600.0)
                p50 = now + rem + travel
                p10 = now + travel + 300.0
            else:
                continue
            if p50 <= t + 1200.0:
                continue
            self.late_seen[d] = t
            self.hab["late_detected"] += 1
            h_avail = max((p10 - now) / 3600.0, 0.0)
            hf = self.planner.cfg.hours_to_full if self.planner is not None else None
            if hf is None:
                continue
            ready_now = [b for b in inv.charging[s] if hf(float(world.soc[b])) <= h_avail]
            start = sorted(
                (b for b in inv.waiting[s] if hf(float(world.soc[b])) <= h_avail),
                key=lambda b: -float(world.soc[b]),
            )[: len(inv.free_chargers[s])]
            need = max(k - len(ready_now), 0)  # spare full packs are not reserved: no credit
            if need <= len(start):
                if world._handoff(d, p10, p50, [int(b) for b in start[:need]]):
                    self.hab["handoffs"] += 1
                    self.bk[d] = replace(booked, eta=p50, hold_from=p10 - HANDOFF_HOLD_LEAD_S)
                    self.late_seen[d] = p50
            elif tap:  # only his own word is sure enough to keep a pair off the shelf longer
                world._hold_longer(d, p50)
                self.hab["held_longer"] += 1
                self.bk[d] = replace(booked, eta=p50)
                self.late_seen[d] = p50

    def _ready_check(self, world, d, booked: _SwapBooking, hf, now) -> None:
        """45 min ahead: will his pair be full at t? Full packs not held for other bookings
        plus packs charging that finish by t. If not, move the booking to a nearby shop
        that has them (weighted routing), else plug packs in now and push the time."""
        inv = world.inventory
        full = float(world.full_soc)
        s, t, k = booked.station, booked.eta, booked.packs
        h = max((booked.hold_from - now) / 3600.0, 0.0)

        def avail(x: int) -> int:
            held = sum(b.packs for other, b in self.bk.items() if b.station == x and other != d)
            f = sum(1 for b in inv.ready[x] if world.soc[b] >= full)
            c = sum(1 for b in inv.charging[x] if hf(float(world.soc[b])) <= h)
            return f + c - held

        if avail(s) >= k:
            return
        st = world.stations
        dist0 = _km(st.lat[s], st.lon[s], st.lat, st.lon)
        open_ = world.open_mask()
        alt = [
            int(x)
            for x in np.nonzero(dist0 <= self.redirect_km)[0]
            if x != s and open_[x] and avail(int(x)) >= k + 1
        ]
        if alt:
            travel_min = self._road_km(world, d) * self._minutes_per_km(world, d)
            s1 = self._route(world, d, s, alt, 0, k, travel_min)
            world._move_booking(d, s1, t)
            self.bk[d] = _SwapBooking.scheduled(s1, t, k, booked.coins)
            self.hab["rebooked_shop"] += 1
            return
        wait = sorted(inv.waiting[s], key=lambda b: -float(world.soc[b]))
        start = wait[: max(min(len(inv.free_chargers[s]), k), 0)]
        if start:
            t1 = now + 3600.0 * max(hf(float(world.soc[b])) for b in start) + BOOKING_HOLD_LEAD_S
            eta = max(t, t1)
            world._move_booking(d, s, eta, [int(b) for b in start])
            self.bk[d] = _SwapBooking.scheduled(s, eta, k, booked.coins)
            self.hab["rebooked_time"] += 1

    def _usual_stop(self, d: int, h0: float) -> bool:
        """A stop starting within an hour of his usual break (seen on 2+ days) is a break."""
        hs = self.stop_hours.get(d, [])
        if len(hs) < 3:
            return False
        med = float(np.median(hs[:-1]))
        return abs((h0 - med + 12) % 24 - 12) <= 1.0

    def _heading(self, world: Any) -> None:
        lat, lon = np.asarray(world.drv_lat, float), np.asarray(world.drv_lon, float)
        self._head = (lat - self._prev_pos[0], (lon - self._prev_pos[1]) * 0.877)
        self._prev_pos = (lat.copy(), lon.copy())

    def rel(self, d: int) -> float:
        return float(self.rel_a[d] / (self.rel_a[d] + self.rel_b[d]))

    def _bookings(self, world: Any, vsoc: np.ndarray) -> None:
        """Booked swap: 'next swap at shop X on your route around HH:MM, pair reserved'.
        X: on his heading, packs forecast ready then (the promise), quieter shops first."""
        if self._margin50 is None:
            return
        pl = self.planner
        _, live, _ = pl.fc.arrivals(vsoc)
        st = world.stations
        open_ = world.open_mask()
        h_now = world.local_hour(world.now)
        t_now = world.now.timestamp()
        committed = self._committed_now(t_now, self._margin50.shape)
        for d in np.nonzero(np.isfinite(live) & (live >= 1.0) & (live <= 3.0))[0]:
            d = int(d)
            if (
                d in self.bk
                or self.bk_today[d]
                or self.la_today[d]
                or self.lookahead_outcomes.has_pending(d)
            ):
                continue
            sl = self.slots.get(d)  # calibration v4: a standing slot covers its own visit only
            if sl is not None and abs((h_now + float(live[d]) - sl[1] + 12) % 24 - 12) <= 2.0:
                continue
            if self.offers_today[d] >= self.guard.max_per_day:
                continue
            s0 = int(pl.fc.station[d])
            k = 2 if self.seg[d] == 0 else 1
            j = min(int(live[d]), 3)
            t_slot = t_now + 3600.0 * float(live[d])
            hold_j = self._commitment_hour(t_slot - BOOKING_HOLD_LEAD_S, t_now)
            hod = (h_now + live[d]) % 24
            dist0 = _km(st.lat[s0], st.lon[s0], st.lat, st.lon)
            dlat, dlon = st.lat - world.drv_lat[d], (st.lon - world.drv_lon[d]) * 0.877
            ahead = dlat * self._head[0][d] + dlon * self._head[1][d] >= 0.0
            ok = [
                int(s)
                for s in np.nonzero(dist0 <= self.redirect_km)[0]
                if open_[s]
                and _posted_open(world, s, hod)
                and np.all(
                    self._margin50[s, hold_j : j + 1] - committed[s, hold_j : j + 1] >= k + 1
                )
            ]
            if not ok:
                self._skip("booking: no shop with packs ready then")
                continue
            road_km = self._road_km(world, d)
            travel_min = road_km * self._minutes_per_km(world, d)
            best = self._route(world, d, s0, ok, j, k, travel_min, committed, ahead)
            if best < 0:
                self._skip("booking: no shop with packs ready then")
                continue
            det = max(float(travel_min[best] - travel_min[s0]), 0.0)
            sw = pl.fc.swap_soc[d]
            soc_at_swap = float(sw) if np.isfinite(sw) else float(pl.fc.fleet_swap_soc)
            km_det = max(float(road_km[best] - road_km[s0]), 0.0)
            off = self._make(
                world,
                d,
                "booking",
                det + self.hassle,
                soc_at_swap,
                float(vsoc[d]) - self.pct_km[int(self.seg[d])] * km_det,
                k,
                {"target": best, "eta_h": float(live[d])},
            )
            if off is None:
                continue
            self.bk_today[d] = True
            self.hab["booking_offers"] += 1
            ok = world._book_ask(d, best, t_slot, off)  # answer logged via result()
            if ok:
                self.hab["booking_yes"] += 1
                self.bk[d] = _SwapBooking.scheduled(best, t_slot, k, int(off["coins"]))
                committed[best, hold_j:] += k

    @staticmethod
    def _commitment_hour(at: float, now: float) -> int:
        return max(0, int((at - now) // 3600))

    def _committed_now(self, now: float, shape: tuple[int, int]) -> np.ndarray:
        """Cumulative pack commitments for offers, counted in full from their due slot."""
        committed = np.zeros(shape, dtype=int)
        for booked in self.bk.values():
            committed[booked.station, self._commitment_hour(booked.hold_from, now) :] += (
                booked.packs
            )
        for station, eta, packs in self.lookahead_outcomes.pending_arrivals():
            committed[station, self._commitment_hour(eta, now) :] += packs
        return committed

    def _firm_now(self, t_now: float, shape) -> np.ndarray:
        firm = np.zeros(shape)
        for d, booked in self.bk.items():
            j = int((booked.eta - t_now) // 3600)
            if 0 <= j < shape[1]:
                firm[booked.station, j] += booked.packs * self.rel(d)
        return firm

    def _firm(self, world: Any) -> None:
        """Booked and standing-slot arrivals feed the planner as near-certain demand."""
        pl = self.planner
        if pl is None:
            return
        n_s = int(world.stations.n)
        pl.firm = self._firm_now(world.now.timestamp(), (n_s, int(pl.lookahead)))

    def booking_outcome(self, world: Any, drv: int, kept: bool, s: int) -> None:
        d = int(drv)
        self.checked.discard(d)
        b = self.bk.pop(d, None)
        if kept:
            self.rel_a[d] += 1
            self.hab["kept"] += 1
            coins = b.coins if b is not None else 0
            if coins:
                self.book.earn(
                    d,
                    coins,
                    False,
                    self.week(world),
                    {"wear_avoided_rupees": self.value["booking"]},
                )
                self.coins_week[self.week(world)] += coins
                self.budget += self.value["booking"] - coins * self.rates.company_rupees_per_coin
            hod = world.local_hour(world.now)
            self.kept[d].append((int(s), hod))
            self._maybe_slot(world, d, int(s), hod)
        else:
            self.rel_b[d] += 1
            self.hab["missed"] += 1

    def _maybe_slot(self, world: Any, d: int, s: int, hod: float) -> None:
        if d in self.slots or self._day(world) - self.slot_offer_day[d] < 7:
            return
        near = [h for st_, h in self.kept[d] if st_ == s and abs((h - hod + 12) % 24 - 12) <= 1]
        if len(near) < self.slot_after:
            return
        self.slot_offer_day[d] = self._day(world)
        k = 2 if self.seg[d] == 0 else 1
        h_slot = float(np.median(near))
        sw = self.planner.fc.swap_soc[d]
        soc_at_swap = float(sw) if np.isfinite(sw) else float(self.planner.fc.fleet_swap_soc)
        off = self._make(
            world, d, "slot", self.hassle, soc_at_swap, soc_at_swap, k, {"target": s, "hod": h_slot}
        )
        if off is None:
            return
        self.hab["slot_offers"] += 1
        ok = world._slot_ask(d, s, h_slot, off)
        if ok:
            self.hab["slot_yes"] += 1
            self.slots[d] = (s, h_slot, self._day(world))

    def slot_confirmed(self, world: Any, drv: int, s: int, t_epoch: float, coins: int) -> None:
        k = 2 if self.seg[int(drv)] == 0 else 1
        self.bk[int(drv)] = _SwapBooking.scheduled(int(s), float(t_epoch), k, int(coins))
        self.hab["slot_confirms"] += 1

    def slot_skipped(self, world: Any, drv: int) -> None:
        self.hab["slot_skips"] += 1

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
        if kind == "lookahead":
            self.lookahead_outcomes.observe_target_visit(
                int(drv), int(station), world.now.timestamp()
            )
        self.bad_seen[int(drv), int(station)] += 1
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
            now = world.now.timestamp()
            held: Counter[int] = Counter()
            for other, booked in self.bk.items():
                if other != d and booked.hold_from <= now:
                    held[booked.station] += booked.packs

            def available(s: int) -> int:
                return sum(1 for b in inv.ready[s] if world.soc[b] >= full) - held[s]

            if available(s0) >= k:
                return self._skip("redirect: full packs here")
            st = world.stations
            open_ = world.open_mask()
            dist0 = _km(st.lat[s0], st.lon[s0], st.lat, st.lon)
            ok = [
                int(s)
                for s in np.argsort(dist0)
                if s != s0 and dist0[s] <= self.redirect_km and open_[s] and available(s) >= k + 1
            ]
            if not ok:
                return self._skip("redirect: no nearby station with stock")
            road_km = self._road_km(world, d)
            ok = self._reachable(d, ok, soc, road_km)
            if not ok:
                return self._skip("redirect: reserve")
            min_per_km = self._minutes_per_km(world, d)
            travel_min = road_km * min_per_km
            arrival_h = (world.local_hour(world.now) + travel_min / 60.0) % 24.0
            ok = [s for s in ok if _posted_open(world, s, arrival_h[s])]
            if not ok:
                return self._skip("redirect: closed at estimated arrival")
            s1 = self._route(world, d, s0, ok, 0, k, travel_min)
            minutes = max(float(road_km[s1] - road_km[s0]), 0.3) * min_per_km + 2.0
            plan = {"target": s1}
            soc_after = soc - self.pct_km[seg] * float(road_km[s1])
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
        if kind in ("booking", "slot"):  # ADR 019: coins taper as the habit forms
            share = max(self.taper[1], 1.0 - self.taper[0] * len(self.kept.get(d, [])))
            coins = max(int(round(coins * share)), 1)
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
        if accepted and offer["kind"] not in ("booking", "slot"):
            self.coins_week[self.week(world)] += offer["coins"]
            val = (
                {"stranding_avoided": 1.0, "minutes_saved": 10.0}
                if offer["kind"] in ("redirect", "lookahead")
                else {"wear_avoided_rupees": offer["value_rupees"]}
            )
            self.book.earn(d, offer["coins"], offer["testing"], self.week(world), val)
            self.budget += offer["value_rupees"] - cost
        offered_at = world.now.timestamp()
        row: dict[str, Any] = {
            "t": offered_at,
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
        if offer["kind"] == "lookahead" and "target" in offer:
            eta_h = float(offer.get("eta_h", 2.0))
            expires_at = offered_at + (eta_h + LOOKAHEAD_EXPIRY_GRACE_H) * 3600.0
            row["eta_h"] = eta_h
            row["distance_km"] = offer.get("distance_km")
            row["follow_through"] = self.lookahead_outcomes.record_offer(
                d,
                int(offer["target"]),
                offered_at,
                expires_at,
                bool(accepted),
                expected_at=offered_at + eta_h * 3600.0,
                packs=2 if self.seg[d] == 0 else 1,
            )
        self.log.append(row)

    def summary(self) -> dict:
        n = len(self.log)
        acc = sum(o["accepted"] for o in self.log)
        return {
            "mode": self.mode,
            "offers": n,
            "accepted": acc,
            "by_kind": {
                k: sum(1 for o in self.log if o["kind"] == k)
                for k in ("redirect", "lookahead", "evening", "booking", "slot")
            },
            "habits": dict(self.hab),
            "slots_active": len(self.slots),
            "habit_strength": round(float(self.slot_in.sum() / max(self.slot_all.sum(), 1)), 3),
            "slot_share_by_day": {
                int(k): round(v[1] / max(v[0], 1), 4) for k, v in sorted(self.day_sw.items())
            },
            "coins_by_week": {int(k): int(v) for k, v in sorted(self.coins_week.items())},
            "coins_paid": int(sum(self.coins_week.values())),
            "broken_promises": len(self.broken),
            "best_time_sent": self.best_time_sent,
            "lookahead_follow_through": self.lookahead_outcomes.counts(),
            "coins_issued": sum(o["coins"] for o in self.log if o["accepted"]),
            "testing_coins_by_week": self.book.testing_by_week(),
            "company_cost_rupees": round(self.book.company_cost_rupees(), 1),
            "budget_left_rupees": round(self.budget, 1),
            "skips": dict(sorted(self.skips.items(), key=lambda kv: -kv[1])),
            "routing": {
                "decisions": self.route_n,
                "not_nearest": self.route_far,
                "not_nearest_share": round(self.route_far / max(self.route_n, 1), 3),
            },
        }
