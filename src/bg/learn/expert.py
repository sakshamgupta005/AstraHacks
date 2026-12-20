"""Fixed-swap hindsight teacher. Public pack telemetry and baseline charge orders in,
five-minute deferrals out. The horizon ends with the baseline inventory restored.
"""

from dataclasses import dataclass
from heapq import heapify, heapreplace
from time import perf_counter

import numpy as np

from bg.common.config import load_params
from bg.ledger.estimator import EstimatorParams, calendar_fade, cycle_fade, dod_factor
from bg.sim import battery_physics as physics

TICK = 30
STEP = 10  # simulator ticks per decision
HOLD, START, CONTINUE = range(3)
ACTIONS = ("hold", "start_charge", "continue")


@dataclass(frozen=True)
class Order:
    station: int
    release: int
    deadline: int
    duration: int
    weight: float  # calendar wear saved by waiting one tick


def optimise(orders, capacities, opened, step=STEP):
    """Keep the baseline pack assignment and charger order. Both packs of a visit
    have the same hard deadline. Later starts never increase the fixed-temperature
    ledger objective. The original start remains available for tight deadlines.
    """
    from ortools.sat.python import cp_model

    model = cp_model.CpModel()
    lanes = [[(0, i) for i in range(c)] for c in capacities]
    for pool in lanes:
        heapify(pool)
    prior = {}
    starts = [None] * len(orders)
    objective = []
    for i in sorted(range(len(orders)), key=lambda x: orders[x].release):
        job = orders[i]
        s = job.station
        if job.duration <= 0:
            continue
        last = job.deadline - job.duration
        choices = [t for t in range(job.release, last + 1, step) if opened[t, s]]
        if not choices or not lanes[s]:
            raise ValueError("no open start before deadline")
        # Assign to the earliest free baseline charger. No lane can overlap itself.
        free, lane = lanes[s][0]
        heapreplace(lanes[s], (max(free, job.release) + job.duration, lane))
        x = model.new_int_var_from_domain(cp_model.Domain.from_values(choices), f"start_{i}")
        if (s, lane) in prior:
            model.add(x >= prior[s, lane])
        prior[s, lane] = x + job.duration
        starts[i] = x
        objective.append(max(1, round(job.weight * 1e12)) * x)
    model.maximize(sum(objective))
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    status = solver.solve(model)
    if status != cp_model.OPTIMAL:
        raise ValueError(f"teacher solve: {solver.status_name(status)}")
    return np.array(
        [
            solver.value(t) if t is not None else j.release
            for t, j in zip(starts, orders, strict=True)
        ]
    )


class Replay:
    """One row per continuous station residence. Curves index actual 30 s charge ticks.
    A visit takes its assigned packs together. Shortfalls count even if a spare exists.
    """

    def __init__(self, trace):
        self.trace = trace
        self.horizon = len(trace["opens"])
        self.open = np.asarray(trace["opens"], bool)
        self.capacity = np.array(trace["chargers"])
        jobs = trace["jobs"]
        self.ids = np.arange(len(jobs))

        def col(name):
            return np.array([j[name] for j in jobs])

        self.s = col("station")
        self.pack = col("pack")
        self.arrival = col("arrival")
        self.end = col("end")
        self.visit = col("visit")
        self.age = col("age")
        self.temp = col("temp")
        self.target = col("target")
        self.release = np.array([j["starts"][0] if j["starts"] else j["end"] for j in jobs])
        self._curves(col("soc"))
        self.duration = (self.soc < self.target[:, None] - 1e-8).sum(axis=1)
        if np.any(self.duration >= self.soc.shape[1]) or any(len(j["starts"]) > 1 for j in jobs):
            raise ValueError("multi-session or unreachable charge, request charger-session export")
        if not np.allclose(self.soc[self.ids, self.duration], self.target, atol=1e-6):
            raise ValueError("baseline replay diverged")
        self.slope = self.rate[self.ids, self.duration] - self.rate[:, 0]
        self.check(self.release)
        if self.metrics(self.release)["failed"] != trace["failed"]:
            raise ValueError("visit counts differ from the simulator")

    def _curves(self, initial):
        p = load_params()
        spec = physics.PackSpec.from_params(p)
        ep = EstimatorParams.from_params(p)
        self.full = p("charging.full_soc_pct")
        rate = np.full_like(initial, p("charging.default_c_rate"))
        target = np.full_like(initial, p("charging.baseline_target_soc_pct"))
        soc = [initial]
        while np.any(soc[-1] < target - 1e-9):
            next_soc, *_ = physics.charge_step(
                soc[-1],
                rate,
                target,
                TICK,
                spec,
                p("charging.efficiency"),
                p("charging.taper_start_soc"),
                p("charging.taper_min_fraction"),
            )
            if np.array_equal(next_soc, soc[-1]):
                raise ValueError("charge does not progress")
            soc.append(next_soc)
        self.soc = np.stack(soc, axis=1)
        age = self.age[:, None]
        temp = self.temp[:, None]
        self.rate = calendar_fade(ep, temp, self.soc, TICK / 86400, age)
        ah = np.diff(self.soc, axis=1) / 100 * spec.capacity_ah / p("charging.efficiency")
        cyc = cycle_fade(
            ep,
            temp,
            dod_factor(ep, self.soc[:, :-1]),
            ah,
            ah * 3600 / TICK / spec.capacity_ah,
            spec.capacity_ah,
            age,
        )
        self.cum = np.column_stack([np.zeros(len(age)), np.cumsum(cyc + self.rate[:, 1:], axis=1)])

    def check(self, start):
        active = self.duration > 0
        if (
            np.any(start < self.release)
            or np.any(start + self.duration > self.end)
            or np.any(self.release < self.arrival)
        ):
            raise ValueError("release or deadline violation")
        if np.any((start - self.release) % STEP):
            raise ValueError("off the five-minute decision clock")
        if not self.open[start[active], self.s[active]].all():
            raise ValueError("closed start")
        events = np.zeros((self.horizon + 1, len(self.capacity)), int)
        np.add.at(events, (start, self.s), 1)
        np.add.at(events, (start + self.duration, self.s), -1)
        if (events.cumsum(axis=0) > self.capacity).any():
            raise ValueError("charger overlap")

    def solve(self):
        t0 = perf_counter()
        orders = [
            Order(int(s), int(r), int(e), int(d), float(w))
            for s, r, e, d, w in zip(
                self.s, self.release, self.end, self.duration, self.slope, strict=True
            )
        ]
        starts = optimise(orders, self.capacity, self.open)
        self.check(starts)
        return starts, perf_counter() - t0

    def wear(self, i, start, left, right):
        """Integrate hold, simulator charge ramp and ready time exactly once."""
        n = np.minimum(self.duration[i], np.maximum(0, right - start))
        past = np.minimum(self.duration[i], np.maximum(0, left - start))
        return (
            self.rate[i, 0] * np.maximum(0, np.minimum(start, right) - left)
            + self.cum[i, n]
            - self.cum[i, past]
            + self.rate[i, n] * np.maximum(0, right - np.maximum(left, start + self.duration[i]))
        )

    def metrics(self, start):
        n = np.minimum(np.maximum(self.end - start, 0), self.duration)
        partial = (self.visit >= 0) & (self.soc[self.ids, n] < self.full)
        failed = len(np.unique(self.visit[partial])) + self.trace["stranded"]
        total = self.wear(self.ids, start, self.arrival, self.end)
        # Charge the balance of any unfinished ramp, including its calendar wear.
        deficit = self.cum[self.ids, self.duration] - self.cum[self.ids, n]
        return dict(
            failed=int(failed),
            partial=int(partial.sum()),
            stranded=self.trace["stranded"],
            visits=int(np.unique(self.visit[self.visit >= 0]).size + self.trace["stranded"]),
            unfilled=int((n < self.duration).sum()),
            wear=float((total + deficit).sum()),
        )

    def oracle_wait(self):
        """Reconstruct Part 1's charger queues for these handouts only. The probe
        exports a total, so check that before pricing each wait in the same ledger.
        This diagnostic never enters optimisation, training or action selection.
        """
        p = load_params()
        returned = self.soc[:, 0].copy()
        initial = self.arrival == 0
        returned[initial] = np.minimum(returned[initial], p("drivers.swap_threshold_soc_mean"))
        hours = np.maximum(self.full - returned, 0) / (100 * p("charging.default_c_rate"))
        waits = np.zeros(len(self.ids))
        handed = self.ids[self.visit >= 0]
        handed = handed[np.argsort(self.visit[handed], kind="stable")]
        for s, n in enumerate(self.capacity):
            idx = handed[self.s[handed] == s]
            available = np.full(n, np.inf)
            for i in idx[np.argsort(-self.end[idx])]:
                plug = available.argmax()
                deadline = self.end[i] * TICK / 3600
                finish = min(deadline, available[plug])
                waits[i] = deadline - finish
                available[plug] = finish - hours[i]
        if round(float(waits.sum()), 1) != self.trace["oracle"]["wait_h_limited"]:
            raise ValueError("charger wait differs from Part 1 oracle")
        return waits * 3600 / TICK

    def benchmark(self, start):
        base = self.metrics(self.release)
        teacher = self.metrics(start)
        # Matched unlimited relaxation: no waiting full after the charge ramp.
        bound = self.metrics(self.end - self.duration)
        handed = self.visit >= 0
        waits = self.end - start - self.duration
        oracle = self.oracle_wait()
        delta = (waits - oracle) * self.slope
        if any(teacher[key] > base[key] for key in ("partial", "failed", "unfilled")):
            raise ValueError("teacher violated baseline service or restoration")
        return dict(
            baseline=base,
            teacher=teacher,
            relaxed=bound,
            teacher_wait_h=float(waits[handed].mean() / 120),
            projected_oracle_wear=float(bound["wear"] + oracle @ self.slope),
            inventory_gap=float(delta[~handed].sum()),
            handout_gap=float(delta[handed].sum()),
            sim_oracle=self.trace["oracle"],
        )
