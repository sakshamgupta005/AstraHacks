"""One existing Part 1 baseline per process. Observe only guarded policy callbacks."""

import argparse
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scripts import part1_probe as probe

from bg.forecast.model import FleetForecaster, ForecastParams
from bg.learn.worlds import Settings
from bg.sim.policies.baseline import BaselinePolicy


class Recorder(BaselinePolicy):
    def __init__(self, params, settings):
        super().__init__(params)
        self.fp = ForecastParams.from_params(params)
        self.settings = settings
        self.jobs = []
        self.current = {}
        self.context = []
        self.opens = []
        self.visits = {}
        self.ids = []

    def arrive(self, w, s, b, t):
        self.current[b] = len(self.jobs)
        self.jobs.append(
            dict(
                pack=int(b),
                station=self.ids.index(s),
                arrival=t,
                soc=float(w.soc[b]),
                temp=float(w.temp[b]),
                age=(w.now - w.commissioned_at[b]).total_seconds() / 86400,
                end=self.settings.hours * 120,
                visit=-1,
                starts=[],
                target=None,
            )
        )

    def setup(self, w):
        coords = np.column_stack([w.stations.lat, w.stations.lon])
        km = np.linalg.norm(
            (coords - coords[(self.settings.seed % 100) % self.settings.stations]) * [111, 97.35],
            axis=1,
        )
        self.ids = np.argsort(km)[: self.settings.size].tolist()
        self.coords = coords[self.ids].tolist()
        self.chargers = w.stations.n_chargers[self.ids].tolist()
        self.fc = FleetForecaster(
            w.stations.n, w.drivers.home, w.open_h, w.close_h, self.fp, w.nearest_24h
        )
        for s in self.ids:
            for b in (*w.inventory.ready[s], *w.inventory.waiting[s]):
                self.arrive(w, s, b, 0)

    def pick_handout(self, world, station):
        if not self.ids:
            self.setup(world)
        return super().pick_handout(world, station)

    def on_swap(self, world, station, now, driver, soc_in, b_in):
        w = world
        if not self.ids:
            raise RuntimeError("swap before initial snapshot")
        self.fc.on_swap(station, driver, soc_in, w.local_hour(now), (now + w.tz).toordinal())
        if station not in self.ids:
            return
        t = int((now - w.start_ts).total_seconds() / 30) - 1
        key = (t, driver, station)
        out = int(w.driver_batt2[driver] if key in self.visits else w.driver_batt[driver])
        visit = self.visits.setdefault(key, len(self.visits))
        self.jobs[self.current.pop(out)].update(end=t, target=float(w.soc[out]), visit=visit)
        self.arrive(w, station, b_in, t)

    def plan_charging(self, world, now):
        w = world
        if not self.ids:
            self.setup(w)
        t = int((now - w.start_ts).total_seconds() / 30) - 1
        self.opens.append(w.open_mask()[self.ids].tolist())
        if t % 10 == 0:
            hour = w.local_hour(now)
            vsoc = w.soc[w.driver_batt]
            self.fc.roll((now + w.tz).toordinal())
            self.fc.observe(t * 30, vsoc)
            pred = self.fc.predict(hour, 3, vsoc)
            rows = []
            for s in self.ids:
                d = np.hypot(
                    (w.drv_lat - w.stations.lat[s]) * 111, (w.drv_lon - w.stations.lon[s]) * 97.35
                )
                near = np.argsort(d)[:4]
                rows.append(
                    dict(
                        hour=hour,
                        weather=float(w.weather.ambient_c(now)),
                        p50=float(pred["p50"][s]),
                        p90=float(pred["p90"][s]),
                        drivers=[
                            [int(i), float(vsoc[i]), float(d[i]), float(self.fc.active[i])]
                            for i in near
                        ],
                    )
                )
            self.context.append(rows)
        commands = super().plan_charging(w, now)
        for cmd in commands:
            if cmd.battery in self.current:
                self.jobs[self.current[cmd.battery]]["starts"].append(t)
        if t == self.settings.hours * 120 - 1:
            for b, j in self.current.items():
                self.jobs[j]["target"] = float(w.soc[b])
        return commands


def collect(settings, root):
    folder = root / settings.key
    if (folder / "trace.json").exists():
        raise FileExistsError(folder)
    t = time.perf_counter()
    rec = Recorder(probe.R.load_params(), settings)
    # Run the existing evaluation harness. Only station-level aggregates leave the evaluator.
    floors = probe.oracle_floors
    reference = {}

    def evaluate(world, hand, *args):
        reference.update(floors(world, [row for row in hand if row[1] in rec.ids], *args))
        return floors(world, hand, *args)

    argv = [
        "part1_probe",
        "--stock-by-demand",
        "--policy",
        "baseline",
        "--out",
        str(folder / "evaluation"),
    ]
    for k, v in dict(
        seed=settings.seed,
        batteries=settings.packs,
        drivers=settings.drivers,
        stations=settings.stations,
        days=settings.hours // 24,
    ).items():
        argv.extend([f"--{k}", str(v)])
    with (
        patch.object(probe.R, "BaselinePolicy", return_value=rec),
        patch.object(probe, "oracle_floors", evaluate),
        patch.object(sys, "argv", argv),
    ):
        probe.main()
    meta = json.loads((folder / "evaluation/meta.json").read_text())
    rates = meta["probe"]["station_fail"]
    total = sum(rates.get(str(i), [0, 0])[0] for i in rec.ids)
    failed = sum(rates.get(str(i), [0, 0])[1] for i in rec.ids)
    result = dict(
        settings=asdict(settings),
        ids=rec.ids,
        coords=rec.coords,
        chargers=rec.chargers,
        jobs=rec.jobs,
        context=rec.context,
        opens=rec.opens,
        stranded=total - len(rec.visits),
        failed=failed,
        oracle=reference,
        seconds=time.perf_counter() - t,
    )
    assert meta["drivers"] == settings.drivers and meta["stations"] == settings.stations
    assert len(rec.opens) == settings.hours * 120 and reference
    (folder / "trace.json").write_text(json.dumps(result))
    print(folder, rec.ids, rec.chargers, len(rec.jobs), total, failed, result["seconds"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("seed", type=int)
    for key in ("packs", "drivers", "stations", "size", "hours"):
        parser.add_argument("--" + key, type=int, default=getattr(Settings, key))
    parser.add_argument("--root", type=Path, default=Path("data/learn"))
    args = vars(parser.parse_args())
    root = args.pop("root")
    collect(Settings(**args), root)
