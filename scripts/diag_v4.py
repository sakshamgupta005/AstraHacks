"""Session 11 v4 diagnosis (diagnostic runs only, never a measurement).

    uv run python scripts/diag_v4.py run <part1_probe args...>   # probe run + diag.json
    uv run python scripts/diag_v4.py report <dir> [<dir> ...]    # throughput budget, H1-H6

Hooks record, per run: charge sessions (start charge, hours, completed or not), attempts
(swaps and strandings, first attempt vs retry), hourly station state (open, ready, charging,
free chargers, unplugged non-full packs), static station data and charge at swap by group.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
RETRY_H = 3.0  # an attempt within 3 h after the same driver was stranded is a retry


def _install(D: dict) -> None:
    from bg.sim.v2.world import WorldV2
    from bg.sim.world import S_CHARGING, S_SHELF, elapsed_s

    D.update(sess=[], att=[], hourly=[], last_h=-1, start_soc={}, w=None)
    sc0, ec0, log0, step0, sw0 = (
        WorldV2.start_charging,
        WorldV2._end_charging,
        WorldV2._log,
        WorldV2.step,
        WorldV2._do_swap,
    )

    def start_charging(self, b, c_rate, target_soc):
        soc = float(self.soc[b])
        ok = sc0(self, b, c_rate, target_soc)
        if ok:
            D["start_soc"][int(b)] = (soc, elapsed_s(self), float(target_soc))
        return ok

    def end_charging(self, b):
        st = D["start_soc"].pop(int(b), None)
        if st is not None:
            done = float(self.soc[b]) >= st[2] - 1e-6
            D["sess"].append(
                (st[0], float(self.soc[b]), (elapsed_s(self) - st[1]) / 3600.0, int(done))
            )
        return ec0(self, b)

    def do_swap(self, drv, s, out_b, b_in, ev, slot):
        if slot == 0:
            D["att"].append((elapsed_s(self), int(drv), int(s), 1, float(self.soc[b_in]), ""))
        return sw0(self, drv, s, out_b, b_in, ev, slot)

    def _log(self, drv, event, reason, station=-1, soc=float("nan"), **kw):
        if event == "stranded_at_station":
            D["att"].append((elapsed_s(self), int(drv), int(station), 0, float(soc), reason))
        return log0(self, drv, event, reason, station=station, soc=soc, **kw)

    def step(self, dt):
        r = step0(self, dt)
        D["w"] = self
        if "stock0" not in D:
            D["stock0"] = np.bincount(self.station[self.station >= 0], minlength=self.stations.n)
        h = int(elapsed_s(self) // 3600)
        if h != D["last_h"]:
            D["last_h"] = h
            n = self.stations.n
            full = self.full_soc
            on = self.station >= 0
            shelf_low = on & (self.state == S_SHELF) & (self.soc < full)
            charging = on & (self.state == S_CHARGING)
            ready = np.zeros(n, int)
            for s in range(n):
                ready[s] = sum(1 for b in self.inventory.ready[s] if self.soc[b] >= full)
            D["hourly"].append(
                {
                    "h": round(self.local_hour(self.now), 2),
                    "open": self.open_mask().astype(int).tolist(),
                    "ready": ready.tolist(),
                    "charging": np.bincount(self.station[charging], minlength=n).tolist(),
                    "free": [len(self.inventory.free_chargers[s]) for s in range(n)],
                    "unplugged_low": np.bincount(self.station[shelf_low], minlength=n).tolist(),
                    "unplugged_soc": np.histogram(
                        self.soc[shelf_low], bins=[0, 50, 90, full - 1e-9, 101]
                    )[0].tolist(),
                }
            )
        return r

    WorldV2.start_charging = start_charging
    WorldV2._end_charging = end_charging
    WorldV2._do_swap = do_swap
    WorldV2._log = _log
    WorldV2.step = step


def run(argv: list[str]) -> None:
    import part1_probe

    D: dict = {}
    _install(D)
    sys.argv = ["part1_probe.py", *argv]
    part1_probe.main()
    w = D["w"]
    out = Path(argv[argv.index("--out") + 1])
    d = w.drivers
    on0 = w.station >= 0
    diag = {
        "chargers": w.stations.n_chargers.astype(int).tolist(),
        "stock0": D["stock0"].tolist(),
        "stock_end": np.bincount(w.station[on0], minlength=w.stations.n).tolist(),
        "open_h": np.asarray(w.open_h, float).tolist(),
        "close_h": np.asarray(w.close_h, float).tolist(),
        "seg3": d.seg3.astype(int).tolist(),
        "packs": d.packs.astype(int).tolist(),
        "subscriber": np.asarray(getattr(d, "subscriber", np.zeros(d.n, bool)), int).tolist(),
        "threshold": np.asarray(d.threshold_soc, float).round(1).tolist(),
        "sess": D["sess"],
        "att": D["att"],
        "hourly": D["hourly"],
        "full_soc": float(w.full_soc),
        "c_rate": float(w.p("charging.default_c_rate")),
    }
    (out / "diag.json").write_text(json.dumps(diag), encoding="utf-8")


def _wilson(k: int, n: int) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    z, p = 1.96, k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return c - h, c + h


def report(dirs: list[str]) -> None:
    for root in dirs:
        g = json.loads((Path(root) / "diag.json").read_text(encoding="utf-8"))
        m = json.loads((Path(root) / "meta.json").read_text(encoding="utf-8"))
        days = float(m["days"])
        ns = len(g["chargers"])
        ch = np.array(g["chargers"])
        stock = np.array(g["stock0"])
        packs = np.array(g["packs"])
        att = g["att"]
        # first attempts vs retries
        last_strand: dict[int, float] = {}
        first = np.zeros(ns)
        retry = np.zeros(ns)
        ok = np.zeros(ns)
        need = np.zeros(ns)  # packs needed per day from first attempts (not retries)
        strand_first = np.zeros(ns)
        strand_any = np.zeros(ns)
        two_tried = np.zeros(ns)
        for t, drv, s, succ, _soc, why in sorted(att):
            is_retry = drv in last_strand and t - last_strand[drv] <= RETRY_H * 3600
            if is_retry:
                retry[s] += 1
            else:
                first[s] += 1
                need[s] += packs[drv]
            if succ:
                ok[s] += 1
                last_strand.pop(drv, None)
            else:
                strand_any[s] += 1
                if not is_retry:
                    strand_first[s] += 1
                two_tried[s] += "2 station" in why
                last_strand[drv] = t
        H = g["hourly"]
        op = np.array([x["open"] for x in H])  # hours x stations
        open_h_day = op.mean(0) * 24
        sess = np.array(g["sess"]) if g["sess"] else np.zeros((0, 4))
        done = sess[sess[:, 3] == 1] if len(sess) else sess
        t_avg = float(done[:, 2].mean()) if len(done) else float("nan")
        need_d = need / days
        # charges possible per day: new sessions start only while open; each charger also
        # finishes the session it holds at closing (charging continues while closed)
        cap_open = ch * open_h_day / t_avg
        cap_24 = ch * 24.0 / t_avg
        cap_eff = np.minimum(cap_24, cap_open + ch * (open_h_day < 24))
        turn = need_d / np.maximum(stock, 1)
        busy_open = np.array(
            [
                np.mean(
                    [x["charging"][s] / max(ch[s], 1) for x, o in zip(H, op, strict=True) if o[s]]
                )
                if op[:, s].any()
                else 0
                for s in range(ns)
            ]
        )
        closed_waste = np.array(
            [
                np.mean(
                    [
                        min(x["unplugged_low"][s], x["free"][s])
                        for x, o in zip(H, op, strict=True)
                        if not o[s]
                    ]
                )
                if (~op[:, s].astype(bool)).any()
                else 0
                for s in range(ns)
            ]
        )
        empty_open = np.array(
            [
                np.mean([x["ready"][s] < 2 for x, o in zip(H, op, strict=True) if o[s]])
                if op[:, s].any()
                else 0
                for s in range(ns)
            ]
        )
        fr = strand_first / np.maximum(first, 1)
        print(f"\n## {root}  ({m['probe']['packs']} packs, {days:.0f} d)")
        print(
            f"network: packs needed/day {need_d.sum():.0f} (first attempts; retries "
            f"{retry.sum() / days:.0f}/day = "
            f"{100 * retry.sum() / max(retry.sum() + first.sum(), 1):.0f} % of attempts) | "
            f"chargers {ch.sum()} | avg charge time {t_avg:.2f} h | "
            f"charges possible/day open-only {cap_open.sum():.0f}, with overnight "
            f"{cap_eff.sum():.0f}, 24 h {cap_24.sum():.0f} | shelf packs {stock.sum()} | "
            f"turnover needed {need_d.sum() / max(stock.sum(), 1):.2f}/day | "
            f"charger busy while open {100 * np.average(busy_open, weights=ch):.0f} % | "
            f"stranded first attempts {100 * strand_first.sum() / max(first.sum(), 1):.2f} %"
        )
        worst = np.argsort(-fr * (first >= 100 * days / 7))[:5]
        print(
            "| st | first att/day | stranded (first) | 95 % CI | packs needed/day | chargers | "
            "open h/day | charges possible/day (open / +overnight) | shelf packs | turnover/day | "
            "busy open | ready<2 while open | unplugged low pack + free charger while closed | "
            "2 stations tried |"
        )
        print("|" + "---|" * 14)
        for s in worst:
            lo, hi = _wilson(int(strand_first[s]), int(first[s]))
            print(
                f"| {s} | {first[s] / days:.0f} | {int(strand_first[s])} ({100 * fr[s]:.1f} %) | "
                f"{100 * lo:.1f}-{100 * hi:.1f} % | {need_d[s]:.0f} | {ch[s]} | "
                f"{open_h_day[s]:.1f} | "
                f"{cap_open[s]:.0f} / {cap_eff[s]:.0f} | {stock[s]} | {turn[s]:.1f} | "
                f"{100 * busy_open[s]:.0f} % | {100 * empty_open[s]:.0f} % | "
                f"{closed_waste[s]:.1f} | {int(two_tried[s])}/{int(strand_any[s])} |"
            )
        if len(done):
            b = np.digitize(done[:, 0], [10, 30, 50, 70, 90])
            rows = [
                f"{lab}: {done[b == i, 2].mean():.2f} h (n {int((b == i).sum())})"
                for i, lab in enumerate(["<10", "10-30", "30-50", "50-70", "70-90", ">=90"])
                if (b == i).any()
            ]
            us = np.array([x["unplugged_soc"] for x, o in zip(H, op, strict=True) if not o.all()])
            if len(us):
                print(
                    f"H3 unplugged non-full shelf packs (hours with a shop closed), mean count by "
                    f"charge <50 / 50-90 / 90-full: {us.mean(0)[:3].round(1).tolist()}"
                )
            print("H1 charge time by start charge (completed sessions): " + "; ".join(rows))
        seg = np.array(g["seg3"])
        sub = np.array(g["subscriber"])
        soc_sw = {0: [], 1: []}
        for _t, drv, _s, succ, soc, _w in att:
            if succ and seg[drv] == 0:
                soc_sw[int(sub[drv])].append(soc)
        for k, lab in ((1, "subscribers"), (0, "pay-per-swap")):
            x = np.array(soc_sw[k])
            if x.size:
                q = np.percentile(x, [10, 25, 50, 75, 90]).round(0).tolist()
                print(
                    f"H6 {lab}: charge left at swap p10/25/50/75/90 {q}; "
                    f">= 50 %: {100 * (x >= 50).mean():.0f} % of their swaps (n {x.size})"
                )


if __name__ == "__main__":
    if sys.argv[1] == "run":
        run(sys.argv[2:])
    else:
        report(sys.argv[2:])
