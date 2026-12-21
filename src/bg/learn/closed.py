"""Station-slot policies. Only the hindsight teacher loads a future swap tape."""

import math
from dataclasses import replace

import numpy as np

from bg.scheduler.core import Z90, cover_packs
from bg.sim.policies.scheduler import OvernightScheduler

FEATURES = (
    "ready",
    "charging",
    "waiting",
    "free",
    "capacity",
    "hour",
    "pair_share",
    "mean_soc",
    "max_soc",
    "rush_in",
    "peak",
    "next",
    "three",
    "six",
    "total",
    "cover",
    "surplus",
    "booked",
    "open",
    "valve",
)


def reserve(profile, firm, share, cfg, peak_slot):
    # If the peak is within a charge lead, cover through its full hour.
    lead = cfg.hours_to_full(cfg.typical_return_soc)
    horizon = max(lead, peak_slot + 1) if peak_slot <= math.ceil(lead) else lead
    return cover_packs(profile, horizon, share, cfg, firm)


def graph(world):
    """Registered positions and redirect destinations only."""
    st = world.stations
    d = 111 * np.hypot(st.lat[:, None] - st.lat, 0.877 * (st.lon[:, None] - st.lon))
    edges = np.zeros_like(d)
    for s, row in enumerate(d):
        neighbors = np.argsort(row)[1:5]
        edges[s, neighbors] = 1 / (1 + row[neighbors])
        edges[s, st.nearest_other[s]] += 1
    return edges / edges.sum(1, keepdims=True)


def slot(world, now, s, profile, share, firm, cfg, opened, valve):
    inv = world.inventory
    waiting = list(inv.waiting[s])
    soc = world.soc[waiting] if waiting else None
    ready = len(inv.ready[s])
    active = len(inv.charging[s])
    free = len(inv.free_chargers[s])
    forecast = profile.copy()
    if firm is not None:
        length = min(len(forecast), len(firm))
        forecast[:length] += firm[:length]
    peak = float(forecast.max())
    rush = int(forecast.argmax())
    # Reserve through one typical charge lead time, including firm bookings.
    lead = cfg.hours_to_full(cfg.typical_return_soc)
    cover = cover_packs(profile, lead, share, cfg, firm)
    imminent = peak > 0 and forecast[0] >= 0.8 * peak
    pre = peak > 0 and rush <= math.ceil(lead)
    row = [
        ready,
        active,
        len(waiting),
        free,
        int(world.stations.n_chargers[s]),
        world.local_hour(now),
        share,
        float(soc.mean()) if waiting else 0,
        float(soc.max()) if waiting else 0,
        rush,
        peak,
        forecast[0],
        forecast[:3].sum(),
        forecast[:6].sum(),
        forecast.sum(),
        cover,
        ready + active - cover,
        0 if firm is None else firm.sum(),
        opened,
        valve,
    ]
    return row, imminent, pre


class Controller(OvernightScheduler):
    def __init__(self, params, arm, folder):
        super().__init__(params)
        self.arm = arm
        self.lock = arm.endswith("_lock")
        self.upper = replace(self.cfg, z=Z90)
        self.samples = []
        self.labels = []
        self.observed = []
        self.windows = []
        self.force = set()
        self.cover = None
        self.interventions = 0
        self.learned_orders = 0
        self.ceiling_checks = []
        self.adj = None
        self.model = None
        self.teacher = arm == "teacher"
        if self.teacher:
            with np.load(folder / "baseline/history.npz") as tape:
                swaps = tape["swaps"]
                self.future = [swaps[swaps[:, 0] == s, 1] for s in range(tape["stock"].shape[1])]
        elif arm != "rule":
            from bg.learn.imitation import load

            self.model = load(folder.parent, arm.removesuffix("_lock"))

    def _deadline_plan(self, world, now, s, prof):
        self.profiles.append(prof.copy())
        if self.model is not None or self.teacher:
            return []
        return super()._deadline_plan(world, now, s, prof)

    def _refresh(self, world, now):
        self.profiles = []
        super()._refresh(world, now)
        if not self.profiles:
            return
        if self.adj is None:
            self.adj = graph(world)
        opened = world.open_mask(now)
        rows = []
        rush = []
        before = []
        for s, p in enumerate(self.profiles):
            firm = None if self.firm is None else self.firm[s]
            x, r, b = slot(
                world,
                now,
                s,
                p,
                self.pair_share(s),
                firm,
                self.upper,
                opened[s],
                s in self.valve_on,
            )
            rows.append(x)
            rush.append(r)
            before.append(b)
        x = np.asarray(rows, dtype=np.float32)
        self.samples.append(x)
        self.windows.append(rush)
        self.labels.append(np.zeros(len(x), dtype=int))
        if self.model is None:
            return
        counts = self.model(x, self.adj)
        self.force = set()
        self.cover = x[:, FEATURES.index("cover")].copy()
        inv = world.inventory
        for s in range(len(x)):
            if before[s]:
                self.cover[s] = reserve(
                    self.profiles[s],
                    None if self.firm is None else self.firm[s],
                    self.pair_share(s),
                    self.upper,
                    int(x[s, FEATURES.index("rush_in")]),
                )
            if self.lock and (rush[s] or before[s]):
                self.force.add(s)
            waiting = sorted(inv.waiting[s], key=lambda b: -world.soc[b])
            n = int(np.clip(round(float(counts[s])), 0, len(waiting)))
            # At protected stations the learned order cannot displace the
            # baseline plug order. Leave all available plugs to the shield.
            if s in self.force:
                n = 0
            self._queue[s] = [(now.timestamp(), b) for b in waiting[:n]]
        self.ceiling_checks.append(self.cover.copy())

    def plan_charging(self, world, now):
        if self.teacher:
            self._setup(world)
            self._refresh(world, now)
            cmds = self.hindsight(world, now)
        else:
            cmds = super().plan_charging(world, now)
        if self.cover is not None:
            self.learned_orders += sum(
                int(world.station[c.battery]) not in self.valve_on for c in cmds
            )
            initial = len(cmds)
            self.shield(world, now, cmds)
            self.interventions += len(cmds) - initial
        if self.samples:
            for cmd in cmds:
                self.labels[-1][world.station[cmd.battery]] += 1
        self.observed.append([len(r) for r in world.inventory.ready])
        return cmds

    def shield(self, world, now, cmds):
        # The rule scheduler supports unattended starts. Restore the P90
        # reserve even if the shop is closed. Recheck after every swap tick.
        planned = {cmd.battery for cmd in cmds}
        inv = world.inventory
        for s, cover in enumerate(self.cover):
            ready = len(inv.ready[s])
            if s not in self.force and ready >= cover:
                continue
            cap = len(inv.free_chargers[s])
            used = sum(b in planned for b in inv.waiting[s])
            # Fill every available plug under the lock. Otherwise require
            # at least enough orders to cover the outstanding P90 deficit.
            lead = self.upper.hours_to_full(self.upper.typical_return_soc)
            soon = sum(self.upper.hours_to_full(world.soc[b]) <= lead for b in inv.charging[s])
            count = cap if s in self.force else min(cap, max(0, int(cover) - ready - soon))
            extra = self._plug(world, now, s, cap)
            orders = [c for c in extra if c.battery not in planned][: max(0, count - used)]
            self._planned.update(c.battery for c in orders)
            cmds.extend(orders)

    def pause_charging(self, world, now):
        return [] if self.teacher else super().pause_charging(world, now)

    def hindsight(self, world, now):
        """Cut only surplus starts. Cover future demand net of conservative plug throughput."""
        inv = world.inventory
        ts = now.timestamp()
        cmds = []
        for s in np.flatnonzero(world.open_mask(now)):
            cap = len(inv.free_chargers[s])
            if not cap or not inv.waiting[s]:
                continue
            tape = self.future[s]
            left = tape[tape > ts]
            # Next six hours at full cover, then allow half of charger capacity to turn
            # over every three hours. Do not count recharges after closing.
            close = world.close_h[s]
            hours = 24 if close >= 24 else max(0, close - world.local_hour(now))
            turns = np.maximum(0, np.minimum((left - ts) / 3600, hours) - 6)
            need = max(
                np.arange(1, len(left) + 1) - turns * world.stations.n_chargers[s] / 6, default=0
            )
            target = math.ceil(need) + 6
            short = target - len(inv.ready[s]) - len(inv.charging[s])
            cmds.extend(self._plug(world, now, s, min(cap, short)))
        return cmds

    def export(self, out):
        x = np.asarray(self.samples)
        y = np.asarray(self.labels)
        np.savez_compressed(
            out / "slots.npz",
            x=x,
            y=y,
            adj=self.adj,
            stock=self.observed,
            rush=self.windows,
            shield=self.ceiling_checks,
        )
        return dict(
            slots=int(y.size),
            starts=int(y.sum()),
            shield_starts=self.interventions,
            model_starts=self.learned_orders,
        )
