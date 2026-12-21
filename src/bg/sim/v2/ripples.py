"""Ripples (ADR 017, hidden truth, every policy): queues at the counter, shops that react
to lost traffic and copy hoarding neighbours, chaos days, and the ripple trace that follows
each chaos event through the bots it touches, hop by hop.

Queues: each station has 1-2 staff; a visit takes `queue.handover_min` (+1 min per extra
pack). A driver whose wait would exceed his own tolerance tries the next shop on his list;
a booked driver goes first. Shops: a shop's plan compliance (share of Guardian's "wait"
advice it follows) falls when it loses traffic to a neighbour within `react_km`, recovers on
balanced days; a shop next to a busy, always-full neighbour may start hoarding (charging
everything at once). Chaos: about 1 day in 3, a closure, power cut, rain or local spike
(own random stream, so the same for every policy). Ripple trace: hop 1 = bots the event
hits directly; hop n+1 = bots hurt because of a hop-n bot (a station a tagged driver drained
or diverted to, a driver hurt at a tagged station, a shop reacting to a tagged neighbour).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

import numpy as np

from bg.sim.v2.events import Event, affected
from bg.sim.v2.sources import S

DRV_TAG_S = 6 * 3600.0
ST_TAG_S = 3 * 3600.0
MAX_HOP = 4


class Ripples:
    def __init__(self, w) -> None:
        n_s, n_d = w.stations.n, w.drivers.n
        rng = np.random.default_rng((w.seed, 7401))
        nch = np.array(
            [len(w.inventory.free_chargers[s]) + len(w.inventory.charging[s]) for s in range(n_s)]
        )
        self.staff = np.where(nch > np.median(nch), int(S("queue.staff_big")), 1)
        self.free_at = [np.zeros(int(k)) for k in self.staff]
        self.hand_s = S("queue.handover_min") * 60.0
        cv = S("queue.handover_cv")
        self.hand_sd = float(np.sqrt(np.log(1.0 + cv * cv)))
        self.rng_q = np.random.default_rng((w.seed, 7404))
        self.w = w
        self.full_comp = bool(float(w.p("scheduler.full_compliance")))
        self._h = 0
        self.wait_hs: list[tuple[float, int, int]] = []  # (local hour, station, wait min x100)
        self.follow = np.zeros(n_s)  # today's plan decisions followed / made, per shop
        self.decide = np.zeros(n_s)
        self.follow_hist: list[np.ndarray] = []
        self.tol = S("queue.tolerance_min") * np.exp(
            S("queue.tolerance_sd_log") * rng.standard_normal(n_d)
        )
        self.waits: list[float] = []
        self.balks = 0
        # shops
        self.base = w.shops.compliance.copy()
        self.comp = self.base.copy()
        self.hoard = np.zeros(n_s, dtype=bool)
        self.decided: dict[int, tuple[float, bool]] = {}  # pack -> (return time, follows)
        lat, lon = w.stations.lat, w.stations.lon
        d = np.hypot(lat[:, None] - lat[None], (lon[:, None] - lon[None]) * 0.877) * 111.0
        np.fill_diagonal(d, np.inf)
        self.nb = [np.nonzero(d[s] <= S("shop_react.react_km"))[0] for s in range(n_s)]
        self.v_today = np.zeros(n_s)
        self.v_hist: list[np.ndarray] = []
        self.full_acc = np.zeros(n_s)
        self.full_n = np.zeros(n_s)
        self.full_share = np.zeros(n_s)
        self.comp_log: list[float] = []
        self.hoard_log: list[int] = []
        # chaos and ripple trace
        self.n_events = 0
        self.started: set[int] = set()
        self.cas: dict[int, dict] = {}
        self.dtag: dict[int, tuple[int, int, float]] = {}
        self.stag: dict[int, tuple[int, int, float]] = {}
        self.rain_cid = -1
        self.travel_mult = 1.0
        # position in w.events (append-only) -> cascade id; not id(event), which changes on
        # snapshot restore and can be reused after garbage collection (Session 12)
        self.ev_id: dict[int, int] = {}

    # ------------------------------------------------------------------ queues

    def wait_min(self, s: int, el: float) -> float:
        return max(float(self.free_at[s].min()) - el, 0.0) / 60.0

    def _q(self, s: int) -> np.random.Generator:
        return self.w._r(10, s) if self.w.crn else self.rng_q

    def serve(self, s: int, el: float, k: int, prio: bool) -> float:
        i = int(np.argmin(self.free_at[s]))
        m = self.hand_s * float(
            np.exp(self.hand_sd * self._q(s).standard_normal() - 0.5 * self.hand_sd**2)
        )
        dur = m + 60.0 * (k - 1)
        if prio:  # booked: served first, everyone behind waits a little longer
            self.free_at[s][i] = max(el, self.free_at[s][i]) + dur
            w = 0.0
        else:
            start = max(el, float(self.free_at[s][i]))
            self.free_at[s][i] = start + dur
            w = (start - el) / 60.0
        self.waits.append(w)
        self.wait_hs.append((self._h, s, w))
        self.v_today[s] += 1
        return w

    # ------------------------------------------------------------------ shops

    def hourly(self, w) -> None:
        inv, full = w.inventory, w.full_soc
        self._h = int(w.local_hour(w.now))
        if self.full_comp:  # shops follow the plan exactly: no leak, no hoarding
            for s in range(len(self.staff)):
                stock = len(inv.ready[s]) + len(inv.charging[s]) + len(inv.waiting[s])
                if stock:
                    self.full_acc[s] += sum(1 for b in inv.ready[s] if w.soc[b] >= full) / stock
                    self.full_n[s] += 1
            self._activate(w)
            return
        m = w.open_mask()
        for s in np.nonzero(m)[0]:
            s = int(s)
            stock = len(inv.ready[s]) + len(inv.charging[s]) + len(inv.waiting[s])
            if stock:
                self.full_acc[s] += sum(1 for b in inv.ready[s] if w.soc[b] >= full) / stock
                self.full_n[s] += 1
            if not inv.waiting[s] or not inv.free_chargers[s]:
                continue
            for b in sorted(inv.waiting[s], key=lambda b: -float(w.soc[b])):
                if not inv.free_chargers[s]:
                    break
                b = int(b)
                key = float(w.returned_at[b])
                if self.decided.get(b, (None,))[0] != key:  # a new return: decide once
                    self.decided[b] = (key, bool(w._r(5, s).random() < self.comp[s]))
                    self.decide[s] += 1
                    self.follow[s] += self.decided[b][1] and not self.hoard[s]
                if self.hoard[s] or not self.decided[b][1]:
                    w._shop_plug(b)
        self._activate(w)

    def new_day(self, w, day: int) -> None:
        if self.full_n.any():
            self.full_share = self.full_acc / np.maximum(self.full_n, 1)
        self.full_acc[:], self.full_n[:] = 0.0, 0.0
        if self.v_today.any():
            self.v_hist.append(self.v_today.copy())
        self.v_today[:] = 0.0
        self.follow_hist.append(
            np.where(self.decide > 0, self.follow / np.maximum(self.decide, 1), 1.0)
        )
        self.follow[:], self.decide[:] = 0.0, 0.0
        if len(self.v_hist) >= 3 and not self.full_comp:
            self._react(w)
        self.comp_log.append(float(self.comp.mean()))
        self.hoard_log.append(int(self.hoard.sum()))
        self._chaos(w, day)

    def _react(self, w) -> None:
        rng = np.random.default_rng((w.seed, 7403, len(self.v_hist)))
        v, mu = self.v_hist[-1], np.mean(self.v_hist[-7:], axis=0)
        el = w._el()
        for s in range(v.size):
            if mu[s] <= 0:
                continue
            lost = v[s] < 0.85 * mu[s]
            gain = [n for n in self.nb[s] if mu[n] > 0 and v[n] > 1.1 * mu[n]]
            bal = abs(v[s] / mu[s] - 1.0) < 0.1
            if lost and gain:
                self.comp[s] = max(0.3, self.comp[s] - S("shop_react.lost_drop"))
                self._from_station(w, gain, ("s", s), el, "lost traffic to a neighbour")
            elif bal:
                self.comp[s] = min(self.base[s], self.comp[s] + S("shop_react.recover"))
                g = w._r(11, s) if w.crn else rng  # review C1: own stream per station
                if self.hoard[s] and g.random() < S("shop_react.stop_prob"):
                    self.hoard[s] = False
            if not self.hoard[s]:
                busy_full = [
                    n
                    for n in self.nb[s]
                    if (self.hoard[n] or self.full_share[n] >= 0.6) and v[n] > v[s]
                ]
                g = w._r(12, s) if w.crn else rng
                if busy_full and g.random() < S("shop_react.copy_prob"):
                    self.hoard[s] = True
                    w._log_shop(s, "starts_hoarding", "copies a busy, always-full neighbour")
                    self._from_station(w, busy_full, ("s", s), el, "copied a hoarding neighbour")

    # ------------------------------------------------------------------ chaos

    def _chaos(self, w, day: int) -> None:
        rng = np.random.default_rng((w.seed, 7400, day))
        if rng.random() >= S("chaos.day_prob"):
            return
        n = 1 + int(rng.random() < S("chaos.second_prob"))
        loc = w.now + w.tz
        midnight = loc.replace(hour=0, minute=0, second=0, microsecond=0) - w.tz
        kinds = ["shop_closure", "power_cut", "rain", "demand_surge"]
        for _ in range(n):
            k = kinds[int(rng.choice(4, p=[0.3, 0.3, 0.2, 0.2]))]
            h0 = float(rng.uniform(7.0, 18.0))
            dur = {
                "shop_closure": (3, 8),
                "power_cut": (1, 3),
                "rain": (3, 6),
                "demand_surge": (2, 4),
            }[k]
            st = midnight + timedelta(hours=h0)
            en = st + timedelta(hours=float(rng.uniform(*dur)))
            s = int(rng.integers(w.stations.n))
            if k in ("shop_closure", "power_cut"):
                ev = Event(k, st, en, False, station=s)
            elif k == "rain":
                ev = Event(k, st, en, False, magnitude=S("chaos.rain_trip_mult"))
            else:
                ev = Event(
                    k,
                    st,
                    en,
                    False,
                    lat=float(w.stations.lat[s]),
                    lon=float(w.stations.lon[s]),
                    radius_km=2.0,
                    magnitude=S("chaos.spike_mult"),
                )
            w.add_event(ev)
            self.n_events += 1

    def _activate(self, w) -> None:
        """Start a cascade for each chaos event that has just begun (hop 1)."""
        el = w._el()
        for i_e, e in enumerate(w.events):
            if i_e in self.ev_id or not e.active(w.now):
                continue
            cid = len(self.cas)
            self.ev_id[i_e] = cid
            self.cas[cid] = {"kind": e.kind, "hop": defaultdict(set)}
            end_el = (e.end - w.start_ts).total_seconds()
            if e.kind in ("shop_closure", "power_cut"):
                self._add(w, cid, ("s", e.station), 1, end_el + 2 * 3600.0, -1)
            elif e.kind == "demand_surge":
                for d in affected(w, e)["drivers"]:
                    self._add(w, cid, ("d", int(d)), 1, el + DRV_TAG_S, -1)
            elif e.kind == "rain":
                self.rain_cid = cid

    # ------------------------------------------------------------------ ripple trace

    def _add(self, w, cid: int, bot: tuple[str, int], hop: int, until: float, via: int) -> None:
        if hop > MAX_HOP:
            return
        c = self.cas[cid]
        if any(bot in c["hop"][h] for h in range(1, hop + 1)):
            return
        c["hop"][hop].add(bot)
        tags = self.dtag if bot[0] == "d" else self.stag
        old = tags.get(bot[1])
        if old is None or old[2] < w._el() or old[1] > hop:
            tags[bot[1]] = (cid, hop, until)
        why = f"ripple {cid} ({c['kind']}) hop {hop}"
        if bot[0] == "d":
            w._log(bot[1], "ripple", why, station=via)
        else:
            w._log_shop(bot[1], "ripple", why)

    def _tag(self, tags: dict, i: int, el: float):
        t = tags.get(i)
        return t if t is not None and t[2] >= el else None

    def _from_station(self, w, stations, bot, el: float, why: str) -> None:
        for n in stations:
            t = self._tag(self.stag, int(n), el)
            if t is not None:
                self._add(w, t[0], bot, t[1] + 1, el + ST_TAG_S, int(n))
                return

    def hurt(self, w, drv: int, s: int, el: float) -> None:
        """A driver had a bad outcome at s (shut, no pack, partial, long queue, balked)."""
        t = self._tag(self.stag, s, el)
        if t is not None:
            self._add(w, t[0], ("d", drv), t[1] + 1, el + DRV_TAG_S, s)
        elif self.rain_cid >= 0 and self.travel_mult > 1.0:
            self._add(w, self.rain_cid, ("d", drv), 1, el + DRV_TAG_S, s)

    def took(self, w, drv: int, s: int, el: float, diverted: bool, left_full: int, k: int):
        """A tagged driver who was diverted to s, or drained it, passes the ripple on."""
        t = self._tag(self.dtag, drv, el)
        if t is not None and (diverted or left_full < k):
            self._add(w, t[0], ("s", s), t[1] + 1, el + ST_TAG_S, s)

    def summary(self) -> dict:
        rows = defaultdict(list)
        for c in self.cas.values():
            hops = {h: len(v) for h, v in c["hop"].items() if v}
            size = sum(hops.values())
            rows[c["kind"]].append((size, max(hops) if hops else 0, hops))
        out = {}
        for k, r in rows.items():
            per = [sum(x[2].get(h, 0) for x in r) / len(r) for h in range(1, MAX_HOP + 1)]
            out[k] = {
                "events": len(r),
                "mean_size": round(float(np.mean([x[0] for x in r])), 2),
                "mean_depth": round(float(np.mean([x[1] for x in r])), 2),
                "per_hop": [round(x, 2) for x in per],
            }
        w = np.array(self.waits) if self.waits else np.zeros(1)
        pk = [
            (st, x)
            for h, st, x in self.wait_hs
            if S("swaps.peak_morning_start_h") <= h < S("swaps.peak_morning_end_h")
            or S("swaps.peak_evening_start_h") <= h < S("swaps.peak_evening_end_h")
        ]
        pw = np.array([x for _, x in pk]) if pk else np.zeros(1)
        by_s = defaultdict(list)
        for st, x in pk:
            by_s[st].append(x)
        busiest = max(by_s, key=lambda k: len(by_s[k])) if by_s else -1
        return {
            "queue_model": {
                "handover_min_mean": round(self.hand_s / 60.0, 2),
                "handover_cv": S("queue.handover_cv"),
                "staff_per_station": [int(x) for x in self.staff],
            },
            "wait_p90_peak_min": round(float(np.percentile(pw, 90)), 2),
            "wait_mean_peak_min": round(float(pw.mean()), 2),
            "busiest_station_peak": {
                "station": int(busiest),
                "visits": len(by_s.get(busiest, [])),
                "wait_p90_min": round(float(np.percentile(by_s[busiest], 90)), 2)
                if busiest >= 0
                else 0.0,
                "wait_max_min": round(float(np.max(by_s[busiest])), 2) if busiest >= 0 else 0.0,
            },
            "shop_follow_daily": [[round(float(x), 3) for x in r] for r in self.follow_hist],
            "cascades": out,
            "wait_mean_min": round(float(w.mean()), 2),
            "wait_p90_min": round(float(np.percentile(w, 90)), 2),
            "balks": self.balks,
            "chaos_events": self.n_events,
            "shop_compliance_mean": round(float(np.mean(self.comp_log)) if self.comp_log else 0, 3),
            "hoarding_shops_mean": round(
                float(np.mean(self.hoard_log)) if self.hoard_log else 0, 2
            ),
        }
