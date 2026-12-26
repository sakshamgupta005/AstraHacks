"""Session 9, Part 1: one sim_v2 run with evaluation probes (ground truth, never Guardian).

    uv run python scripts/part1_probe.py --seed 43 --policy baseline --batteries 5000 \
        --days 21 --out data/sim_v2/p1/x [--drivers N --stations N] [--level 4 --nudges full]

Adds to meta.json a "probe" block:
- charge handed over (histogram, evening packs excluded), hours >= 90 % per pack-day;
- wear split: calendar by charge band, calendar at 25 C (temperature effect), cycling;
- terminal state: ready packs and stored kWh on shelves at the end, kWh charged;
- per-station visits and failed visits (partial handout or stranded) for N_min;
- oracle floors: unlimited chargers with real charge time ("physical upper bound") and the
  shop's real charger count ("operational ceiling"), on this run's own handouts.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import frontier as F  # noqa: E402
import sim_v2_run as R  # noqa: E402
from bg.sim import aging_truth as AT  # noqa: E402
from bg.sim.v2.world import WorldV2  # noqa: E402
from bg.sim.world import S_CHARGING, S_COOLING, S_SHELF, elapsed_s  # noqa: E402

P: dict = {}


def _install(days: float) -> None:
    P.update(soc_out=[], hand=[], hi_all=0.0, w=None, kwh_ch=0.0, last_soc=None)
    P["cal"] = np.zeros(4)  # <50, 50-90, 90-98, >=98
    P["cal25"] = 0.0
    P["cyc"] = 0.0
    P["fail"] = {}  # station -> [visits, failed visits] (visits = attempt chains, note 7)
    P["chain"] = set()  # drivers stranded since their last successful swap
    P["retry"] = [0, 0]  # retry attempts: [all, stranded again]
    P["st_wear"] = None
    P["strand"] = {}

    swap0 = WorldV2._do_swap

    def do_swap(self, drv, s, out_b, b_in, ev, slot):
        so = float(self.soc[out_b])
        light = bool(getattr(self, "_light_by_choice", False))
        if not light:
            P["soc_out"].append(so)
        # handout record for the oracle floors: time, station, return charge, temp, tau
        P["hand"].append(
            (
                elapsed_s(self),
                int(s),
                float(min(self.ret_soc[out_b], so)),
                float(self.temp[out_b]),
                float(self.truth.tau[out_b]),
            )
        )
        f = P["fail"].setdefault(int(s), [0, 0, 0])
        retry = int(drv) in P["chain"]  # note 7: a retry ends the chain, counted once
        if slot == 0:
            if retry:
                P["chain"].discard(int(drv))
                P["retry"][0] += 1
                f[2] = 1  # the chain's failure is already counted
            else:
                f[0] += 1
                f[2] = 0
        if so < self.full_soc and not light and f[2] == 0:
            f[1] += 1
            f[2] = 1  # one failed visit per visit, even for a pair
            P["part_visits"] = P.get("part_visits", 0) + 1  # review U2: partial among failed
        return swap0(self, drv, s, out_b, b_in, ev, slot)

    WorldV2._do_swap = do_swap

    log0 = WorldV2._log

    def _log(self, drv, event, reason, station=-1, soc=float("nan"), **kw):
        if event == "stranded_at_station":
            if int(drv) in P["chain"]:  # a retry stranded again (note 7)
                P["retry"][0] += 1
                P["retry"][1] += 1
            else:
                P["chain"].add(int(drv))
                f = P["fail"].setdefault(int(station), [0, 0, 0])
                f[0] += 1
                f[1] += 1
        return log0(self, drv, event, reason, station=station, soc=soc, **kw)

    WorldV2._log = _log

    step0 = WorldV2.step

    def step(self, dt):
        r = step0(self, dt)
        h = dt / 3600.0
        P["hi_all"] += h * float((self.soc >= 90.0).sum())
        ch = self.state == S_CHARGING
        if P["last_soc"] is not None and ch.any():
            d = self.soc[ch] - P["last_soc"][ch]
            P["kwh_ch"] += float(np.clip(d, 0, None).sum()) / 100.0
        P["last_soc"] = self.soc.copy()
        on = self.station >= 0  # wear of packs at a station (shelf, charger), by station
        if P.get("st_wear") is None:
            P["st_wear"] = np.zeros(self.stations.n)
        P["st_wear"] += np.bincount(
            self.station[on], weights=self.last_wear[on], minlength=self.stations.n
        )
        P["w"] = self
        return r

    WorldV2.step = step

    edges = np.array([50.0, 90.0, 98.0])
    ts0 = AT.AgingTruth.step

    def tstep(self, temp_c, soc, current_a, bucket, dt_s, active=None):
        d_cal, d_cyc = ts0(self, temp_c, soc, current_a, bucket, dt_s, active)
        s_ = np.asarray(soc, float)
        P["cal"] += np.bincount(np.digitize(s_, edges), weights=d_cal, minlength=4)
        r_t = AT.calendar_rate(np.asarray(temp_c, float), s_, self.ap)
        r_25 = AT.calendar_rate(np.full_like(s_, 25.0), s_, self.ap)
        P["cal25"] += float((d_cal * r_25 / np.maximum(r_t, 1e-30)).sum())
        P["cyc"] += float(np.asarray(d_cyc).sum())
        return d_cal, d_cyc

    AT.AgingTruth.step = tstep


def oracle_floors(w, hand, c_rate: float, full: float) -> dict:
    """Extra wear (SoH points) above 'every pack waits at its return charge', for handouts
    charged just in time: (a) unlimited chargers with real charge time; (b) the station's
    real charger count (backward list scheduling: each charge ends at the latest moment a
    free charger allows). Charge is linear at c_rate; tau grows only during the wait.
    A lower bound on what any policy needs; opening hours are not modelled."""
    ap = w.truth.ap
    if not hand:
        return {"unlimited": 0.0, "limited": 0.0, "wait_h_limited": 0.0}
    H = np.array(hand)
    t, st, ret, temp, tau = H[:, 0] / 3600.0, H[:, 1].astype(int), H[:, 2], H[:, 3], H[:, 4]
    ret = np.minimum(ret, full)
    dur = (full - ret) / 100.0 / c_rate  # hours on the charger
    fac = 100.0 / (2.0 * np.sqrt(np.maximum(tau, 1.0)))  # SoH points per (rate x h)
    r_ret = AT.calendar_rate(temp, ret, ap)
    # ramp: mean rate over a linear climb ret -> full (5-point quadrature)
    q = np.linspace(0, 1, 5)
    r_ramp = np.mean([AT.calendar_rate(temp, ret + x * (full - ret), ap) for x in q], axis=0)
    ramp = (r_ramp - r_ret) * dur * fac
    r_full = AT.calendar_rate(temp, np.full_like(ret, full), ap)
    wait = np.zeros_like(t)
    k = w.stations.n_chargers
    for s in np.unique(st):
        idx = np.nonzero(st == s)[0]
        idx = idx[np.argsort(-t[idx])]
        free = np.full(int(k[s]), np.inf)  # each charger: free until this time (backwards)
        for i in idx:
            j = int(np.argmax(free))
            end = min(t[i], free[j])
            wait[i] = t[i] - end
            free[j] = end - dur[i]
    held = (r_full - r_ret) * wait * fac
    return {
        "unlimited": round(float(ramp.sum()), 3),
        "limited": round(float((ramp + held).sum()), 3),
        "wait_h_limited": round(float(wait.sum()), 1),
        "wait_h_per_handout": round(float(wait.mean()), 3),
        "ramp_per_handout": round(float(ramp.mean()), 6),
    }


def _knobs(a) -> None:
    """Session 10 Part 1b/1c: change one world assumption for a diagnostic run."""
    import bg.sim.v2.world as W2
    from bg.common.weather import HourlyWeather

    if a.km_scale != 1.0:
        bd0 = W2.build_drivers_v2

        def bd(*args, **kw):
            d = bd0(*args, **kw)
            d.daily_km = d.daily_km * a.km_scale
            return d

        W2.build_drivers_v2 = bd
    if a.even_demand:
        from bg.sim.v2 import city as C

        c0 = C.City.corridors

        def cor(self, *args, **kw):
            c = c0(self, *args, **kw)
            c.weight = np.full(c.n, 1.0 / c.n)
            return c

        C.City.corridors = cor
    if a.temp_offset:
        am0 = HourlyWeather.ambient_at
        HourlyWeather.ambient_at = lambda self, e: am0(self, e) + a.temp_offset
    if a.price_scale != 1.0:
        ep0 = WorldV2._eff_price
        WorldV2._eff_price = lambda self, drv, kind: ep0(self, drv, kind) * a.price_scale
    if a.rebalance > 0:
        st0 = WorldV2.step
        state = {"day": None, "moved": 0}

        def step(self, dt):
            r = st0(self, dt)
            h = self.local_hour(self.now)
            d = self._ld()
            if 2.0 <= h < 2.5 and state["day"] != d:  # one truck run a night, 02:00 local
                state["day"] = d
                state["moved"] += _truck(self, a.rebalance)
            P["truck_moved"] = state["moved"]
            return r

        WorldV2.step = step


def _truck(w, share: float) -> int:
    """Move idle shelf packs (full first) from stations above their share of observed
    visits to those below; at most `share` of the shelf stock per night (assumption)."""
    inv, n_s = w.inventory, w.stations.n
    vis = np.array([P["fail"].get(s, [0])[0] for s in range(n_s)], float) + 1.0
    idle = [list(inv.ready[s]) + list(inv.waiting[s]) for s in range(n_s)]
    stock = np.array([inv.stock(s) for s in range(n_s)], float)
    target = stock.sum() * vis / vis.sum()
    gap = target - stock
    cap = int(share * stock.sum())
    moved = 0
    donors = [int(s) for s in np.argsort(gap)]  # most surplus first
    takers = [int(s) for s in np.argsort(-gap) if gap[s] >= 1]
    for t in takers:
        for s in donors:
            while moved < cap and gap[t] >= 1 and gap[s] <= -1 and idle[s]:
                b = idle[s].pop(0)
                inv.remove(s, b)
                w.station[b] = t
                g = inv.ready if w.soc[b] >= w.full_soc else inv.waiting
                g[t][int(b)] = None
                gap[t] -= 1
                gap[s] += 1
                moved += 1
    return moved


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--policy", choices=["baseline", "scheduler"], default="baseline")
    ap.add_argument("--batteries", type=int, default=5000)
    ap.add_argument("--drivers", type=int, default=None)
    ap.add_argument("--stations", type=int, default=None)
    ap.add_argument("--days", type=float, default=21)
    ap.add_argument("--level", type=int, default=4)
    ap.add_argument("--nudges", choices=["off", "spot", "full"], default="full")
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--stock-by-demand", action="store_true", help="shop stock multiplier = 1")
    # Session 10 diagnostic knobs (evaluation worlds only; defaults leave the world as is)
    ap.add_argument("--start", default="2027-02-01")
    ap.add_argument("--world-version", choices=["v2", "v3", "v4"], default=None)
    ap.add_argument("--crn", action="store_true", help="common random numbers (world.crn)")
    ap.add_argument("--km-scale", type=float, default=1.0, help="drivers' daily km x this")
    ap.add_argument("--even-demand", action="store_true", help="all corridors equally popular")
    ap.add_argument("--rebalance", type=float, default=0.0, help="nightly truck: share of shelf")
    ap.add_argument("--temp-offset", type=float, default=0.0, help="ambient + this many C")
    ap.add_argument("--price-scale", type=float, default=1.0, help="drivers' nudge price x this")
    ap.add_argument(
        "--export-sim",
        action="store_true",
        help="also write simulator exports (bots.npz, arrivals.npz) to --out",
    )
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    if (out / "meta.json").exists():
        print("exists", out)
        return
    _install(a.days)
    _knobs(a)
    if a.stock_by_demand:
        import bg.sim.v2.world as W2

        bs0 = W2.build_shops

        def bs(n, seed):
            sh = bs0(n, seed)
            sh.stock_mult[:] = 1.0
            return sh

        W2.build_shops = bs
    sets = list(a.set)
    nud = "off"
    if a.policy == "scheduler":
        la = F.level_args(a.level) if a.level > 0 else []  # 0: knobs only from --set (S12)
        sets = [la[i + 1] for i in range(0, len(la), 2)] + sets  # --set wins over the level
        pa = F.POL[a.nudges]
        nud = pa[1]
        sets += [pa[i + 1] for i in range(2, len(pa), 2)]
    m = R.run(
        "v2",
        "delhi",
        a.batteries,
        a.days,
        a.seed,
        a.policy,
        a.start,
        out if a.export_sim else None,
        story=False,
        sets=sets,
        nudges=nud,
        drivers=a.drivers,
        stations=a.stations,
        world_version=a.world_version,
        crn=a.crn,
    )
    w = P["w"]
    full = float(w.full_soc)
    so = np.array(P["soc_out"])
    on_st = ((w.state == S_SHELF) | (w.state == S_COOLING) | (w.state == S_CHARGING)) & (
        w.station >= 0
    )
    kwh = float(w.p("battery.nominal_kwh"))
    fl = oracle_floors(w, P["hand"], float(w.p("charging.default_c_rate")), full)
    fail = {int(k): v[:2] for k, v in P["fail"].items()}
    vis = sum(v[0] for v in fail.values())
    bad = sum(v[1] for v in fail.values())
    m["probe"] = {
        "level": a.level if a.policy == "scheduler" else None,
        "nudges": a.nudges if a.policy == "scheduler" else None,
        "packs": int(w.n),
        "drivers": int(w.drivers.n),
        "stations": int(w.stations.n),
        "packs_on_vehicles": int(w.drivers.packs.sum()),
        "chargers": int(w.stations.n_chargers.sum()),
        "hist_soc_out": np.histogram(so, bins=[0, 50, 70, 90, 98, 101])[0].tolist(),
        "hi90_h_per_pack_day": P["hi_all"] / (w.n * a.days),
        "cal_lt50_50to90_90to98_ge98": P["cal"].tolist(),
        "cal_at_25c": P["cal25"],
        "cyc": P["cyc"],
        "kwh_charged": P["kwh_ch"] * kwh,
        "end_ready": int(((w.soc >= full) & on_st).sum()),
        "end_shelf_packs": int(on_st.sum()),
        "end_kwh_shelf": float((w.soc[on_st] / 100.0).sum() * kwh),
        "end_kwh_vehicle": float((w.soc[w.station < 0] / 100.0).sum() * kwh),  # review T3
        # the oracle's shelf packs end at their return charge (charged only before leaving)
        "end_kwh_shelf_oracle": float(
            (np.minimum(w.ret_soc[on_st], w.soc[on_st]) / 100.0).sum() * kwh
        ),
        "visits": vis,
        "failed_visits": bad,
        "partial_visits": int(P.get("part_visits", 0)),  # included in failed_visits
        "fail_rate": bad / max(vis, 1),
        "retry_attempts": int(P["retry"][0]),
        "retry_stranded": int(P["retry"][1]),
        "visit_unit": "attempt chain (note 7)",
        "station_fail": fail,
        "floor_instant": m["floor_wear"],
        "floor_unlimited": m["floor_wear"] + fl["unlimited"],
        "floor_limited": m["floor_wear"] + fl["limited"],
        "floor_detail": fl,
        "visits_per_station_day": vis / (w.stations.n * a.days),
        "knobs": {
            k: getattr(a, k)
            for k in ("start", "km_scale", "even_demand", "rebalance", "temp_offset", "price_scale")
        },
        "truck_moved": P.get("truck_moved", 0),
        "station_wear": [round(float(x), 4) for x in P.get("st_wear", [])],
        "wait_p90_peak_min": m.get("ripples", {}).get("wait_p90_peak_min"),
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "meta.json").write_text(json.dumps(m, default=float), encoding="utf-8")
    pr = {k: v for k, v in m["probe"].items() if k != "station_fail"}
    print(json.dumps(pr, default=float))


if __name__ == "__main__":
    main()
