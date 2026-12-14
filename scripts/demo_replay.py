"""Replay one station's day from a field profile (profiles/field_template.yaml).

    python scripts/demo_replay.py --station <id> --profile profiles/field_template.yaml

Arrivals are drawn (Poisson, seeded) from `swaps_by_hour`; returned SoC from
`returned_soc_pct`. The same arrivals run twice, on the station's chargers and packs:
- baseline: what shops do today (rest `dwell_min_before_plug`, plug in while open, to 100 %);
- scheduler: bg.scheduler.core.plan_station (the planner the simulator and API use), with
  the profile's own swaps_by_hour as the forecast.
Shelf calendar wear uses the simulator's Schimpe calendar rate at the profile's shelf
temperature and each pack's SoC, minute by minute. Prints an hour-by-hour table and writes
JSON next to the profile. Fields still marked "assumption" are flagged in the output.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bg.common.config import load_params  # noqa: E402
from bg.scheduler.core import SchedulerConfig, StationState, plan_station  # noqa: E402
from bg.sim import battery_physics as phys  # noqa: E402
from bg.sim.aging_truth import AgingParams, calendar_rate  # noqa: E402

STEP_MIN = 1


def load_profile(path: Path) -> tuple[dict, list[str]]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    vals = {k: v["value"] for k, v in raw.items()}
    assumed = [k for k, v in raw.items() if v.get("source") != "field-measured"]
    return vals, assumed


def run(pr: dict, policy: str, arrivals: list[tuple[float, float]], params) -> dict:
    cfg = SchedulerConfig.from_params(params)
    ap = AgingParams.from_params(params)
    full = float(params("charging.full_soc_pct"))
    c_rate = float(params("charging.default_c_rate"))
    eff = float(params("charging.efficiency"))
    t0s, tmin = (
        float(params("charging.taper_start_soc")),
        float(params("charging.taper_min_fraction")),
    )
    gain = float(params("drivers.min_soc_gain_pct"))
    o, c = pr["opening_hours"]
    temp_h = np.asarray(pr["shelf_temp_c_by_hour"], float)
    prof_h = np.asarray(pr["swaps_by_hour"], float)
    n_ch = int(pr["chargers"])
    soc = np.full(int(pr["packs"]), 100.0)
    charging = np.zeros(soc.size, bool)
    returned = np.full(soc.size, -1e9)
    tau_h = float(pr["pack_age_days"]) * 24.0
    rows = [
        dict(hour=h, arrivals=0, full=0, partial=0, stranded=0, charging_max=0, shelf_wear_pct=0.0)
        for h in range(24 * int(pr["days"]))
    ]
    queue: list[tuple[float, int]] = []
    k = 0
    mins = 24 * 60 * int(pr["days"])
    for m in range(0, mins, STEP_MIN):
        h = m // 60
        hod = h % 24
        is_open = o <= hod < c
        # arrivals
        while k < len(arrivals) and arrivals[k][0] <= m:
            soc_in = arrivals[k][1]
            k += 1
            rows[h]["arrivals"] += 1
            idle = np.nonzero(~charging & (soc >= full))[0]
            if idle.size:
                b, kind = idle[0], "full"
            else:
                b = int(np.argmax(soc))
                kind = "partial" if soc[b] >= soc_in + gain else "stranded"
            rows[h][kind] += 1
            if kind == "stranded":
                continue
            charging[b] = False
            soc[b], returned[b] = soc_in, m
        # charging decisions
        free = n_ch - int(charging.sum())
        if policy == "baseline":
            if is_open:
                for b in np.nonzero(~charging & (soc < full))[0]:
                    if free <= 0:
                        break
                    if m - returned[b] >= pr["dwell_min_before_plug"]:
                        charging[b] = True
                        free -= 1
        else:
            if m % 10 == 0:
                hods = (hod + np.arange(int(params("scheduler.lookahead_h")))) % 24
                prof = prof_h[hods] * ((o <= hods) & (hods < c))
                st = StationState(
                    m * 60.0,
                    n_ch,
                    int((~charging & (soc >= full)).sum()),
                    [float(x) for x in soc[charging]],
                    [(int(b), float(soc[b])) for b in np.nonzero(~charging & (soc < full))[0]],
                )
                queue = list(plan_station(st, prof, cfg).starts)
            while queue and free > 0 and queue[0][0] <= m * 60.0:
                _, b = queue.pop(0)
                if not charging[b] and soc[b] < full:
                    charging[b] = True
                    free -= 1
        rows[h]["charging_max"] = max(rows[h]["charging_max"], int(charging.sum()))
        # physics: charge, and calendar wear on the shelf (not charging) at shelf temp
        if charging.any():
            i = np.nonzero(charging)[0]
            soc[i] = np.minimum(
                soc[i]
                + c_rate * 100 * eff * phys.taper_fraction(soc[i], t0s, tmin) * STEP_MIN / 60,
                100.0,
            )
            charging[i[soc[i] >= 100.0 - 1e-9]] = False
        shelf = ~charging
        dt_h = STEP_MIN / 60
        k_cal = calendar_rate(np.full(shelf.sum(), temp_h[hod]), soc[shelf], ap)
        rows[h]["shelf_wear_pct"] += float(
            100 * (k_cal * (np.sqrt(tau_h + dt_h) - np.sqrt(tau_h))).sum()
        )
        tau_h += dt_h
    tot = {k2: sum(r[k2] for r in rows) for k2 in ("arrivals", "full", "partial", "stranded")}
    tot["shelf_wear_pct"] = round(sum(r["shelf_wear_pct"] for r in rows), 5)
    return {"policy": policy, "totals": tot, "by_hour": rows}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--station", required=True)
    ap.add_argument("--profile", default="profiles/field_template.yaml")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    params = load_params()
    path = Path(a.profile)
    pr, assumed = load_profile(path)
    rng = np.random.default_rng(a.seed)
    arrivals = []
    rs = pr["returned_soc_pct"]
    for d in range(int(pr["days"])):
        for h, lam in enumerate(pr["swaps_by_hour"]):
            for _ in range(rng.poisson(lam)):
                t = (d * 24 + h) * 60 + rng.uniform(0, 60)
                arrivals.append((t, float(np.clip(rng.normal(rs["mean"], rs["sd"]), 2, 60))))
    arrivals.sort()
    res = {p: run(pr, p, arrivals, params) for p in ("baseline", "scheduler")}
    b, s = res["baseline"]["totals"], res["scheduler"]["totals"]
    print(
        f"station {a.station}: {len(arrivals)} arrivals, {pr['chargers']} chargers, "
        f"{pr['packs']} packs, hours {pr['opening_hours']}"
    )
    print("hour  arrivals  partial(b/s)  stranded(b/s)  charging max(b/s)  shelf wear %(b/s)")
    for hb, hs in zip(res["baseline"]["by_hour"], res["scheduler"]["by_hour"], strict=True):
        if hb["arrivals"] or hb["charging_max"] or hs["charging_max"]:
            print(
                f"{hb['hour']:>4}  {hb['arrivals']:>8}  {hb['partial']:>5}/{hs['partial']:<6} "
                f"{hb['stranded']:>6}/{hs['stranded']:<7} {hb['charging_max']:>8}/"
                f"{hs['charging_max']:<8} {hb['shelf_wear_pct']:.5f}/{hs['shelf_wear_pct']:.5f}"
            )
    cut = 1 - s["shelf_wear_pct"] / b["shelf_wear_pct"] if b["shelf_wear_pct"] else 0
    print(
        f"shelf wear: baseline {b['shelf_wear_pct']:.5f} vs scheduler {s['shelf_wear_pct']:.5f}"
        f" SoH-%-points summed over packs ({cut:.1%} less); partial {b['partial']} vs "
        f"{s['partial']}; stranded {b['stranded']} vs {s['stranded']}"
    )
    if assumed:
        print(f"NOT field data yet (source: assumption): {', '.join(assumed)}")
    out = path.with_name(f"replay_{a.station}_{path.stem}.json")
    out.write_text(json.dumps({"station": a.station, "assumed_fields": assumed} | res, indent=1))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
