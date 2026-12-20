"""Observable decision snapshots. Only rollout targets and teacher labels look ahead."""

import json
from pathlib import Path
from time import perf_counter

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

from bg.common.config import load_params, project_root
from bg.learn.expert import ACTIONS, CONTINUE, HOLD, START, STEP, Replay
from bg.learn.worlds import Settings

FEATURES = (
    "soc",
    "temp",
    "age_days",
    "ready",
    "pairs",
    "free",
    "plugs",
    "open",
    "p10",
    "p50",
    "p90",
    "hour",
    "weather",
    "recent",
    "bookings",
    "wait_min",
    "charging",
)
NODE = ("is_driver", "soc_or_p50", "active_or_recent", "ready", "distance", "redirect")
WINDOW = 360  # three hours at 30 seconds


def roads(coords):
    """Public OSM shortest paths (undirected). Fall back to road circuity if disconnected."""
    xy = np.array(coords) * [111.0, 97.35]
    line = np.linalg.norm(xy[:, None] - xy[None, :], axis=-1)
    with np.load(project_root() / "config/cities/cache/delhi/roads.npz") as net:
        pos = np.column_stack([net["lat"], net["lon"]]) * [111.0, 97.35]
        snap = cKDTree(pos).query(xy)[1]
        graph = csr_matrix((net["km"], (net["u"], net["v"])), shape=(len(pos), len(pos)))
        dist = dijkstra(graph, directed=False, indices=snap)[:, snap]
    params = load_params()
    return np.where(np.isfinite(dist), dist, line * params("nudge.road_circuity")), line <= params(
        "nudge.redirect_max_km"
    )


def counts(r, start):
    """Inventory immediately before each start batch. Departures go first."""

    def occupancy(left, right):
        delta = np.zeros((r.horizon + 2, len(r.capacity)), int)
        use = left < right
        np.add.at(delta, (left[use], r.s[use]), 1)
        np.add.at(delta, (right[use], r.s[use]), -1)
        return delta.cumsum(axis=0)[: r.horizon]

    done = np.minimum(start + r.duration, r.end)
    ready_at = np.where(r.duration > 0, done, r.arrival)
    ready = occupancy(np.where(r.target >= r.full, ready_at, r.end), r.end)
    free = r.capacity - occupancy(start + 1, done)
    return ready, free


class Observations:
    def __init__(self, r):
        self.r = r
        ctx = r.trace["context"]
        self.fields = {
            k: np.array([[c[k] for c in row] for row in ctx])
            for k in ("p50", "p90", "hour", "weather", "drivers")
        }
        self.dist, self.redirect = roads(r.trace["coords"])
        self.recent = np.zeros_like(r.open, dtype=int)
        # A paired swap is a single arrival. No unobserved failed demand as input.
        _, first = np.unique(r.visit[r.visit >= 0], return_index=True)
        i = r.ids[r.visit >= 0][first]
        np.add.at(self.recent, (r.end[i], r.s[i]), 1)
        self.recent = self.recent.cumsum(axis=0)
        self.recent[120:] -= self.recent[:-120].copy()

    def features(self, i, t, soc, charging, ready, free):
        r = self.r
        s = r.s[i]
        key = (t // STEP, s)
        p50 = self.fields["p50"][key]
        p90 = self.fields["p90"][key]
        # The shipped forecast supplies P50/P90 only. Mirror its spread for P10.
        return np.column_stack(
            [
                soc,
                r.temp[i],
                r.age[i],
                ready,
                ready // 2,
                free,
                r.capacity[s],
                r.open[t, s],
                np.maximum(2 * p50 - p90, 0),
                p50,
                p90,
                self.fields["hour"][key],
                self.fields["weather"][key],
                self.recent[t, s],
                np.zeros_like(t),
                (t - r.arrival[i]) / 2,
                charging,
            ]
        ).astype("float32")

    def graph(self, ready):
        """One graph per station every five minutes with four drivers and up to four shops."""
        nodes = []
        names = []
        for q, row in enumerate(self.fields["drivers"]):
            for s, drivers in enumerate(row):
                values = [[1, soc, active, 0, d, 0] for _, soc, d, active in drivers]
                labels = [f"driver-{int(d[0])}" for d in drivers]
                for u, station in enumerate(self.r.trace["ids"]):
                    if u == s:
                        continue
                    values.append(
                        [
                            0,
                            self.fields["p50"][q, u],
                            self.recent[q * STEP, u],
                            ready[q * STEP, u],
                            self.dist[s, u],
                            self.redirect[s, u],
                        ]
                    )
                    labels.append(f"station-{station}")
                nodes.append(values + [[0] * len(NODE)] * (8 - len(values)))
                names.append(labels + [""] * (8 - len(labels)))
        return np.asarray(nodes, np.float32), np.asarray(names)


def decisions(r, start):
    """Forced hold until baseline eligibility, then a five-minute clock per order."""

    import pandas as pd

    def expand(left, right):
        sizes = np.maximum(0, (right - left + STEP - 1) // STEP)
        i = np.repeat(r.ids, sizes)
        offset = np.arange(len(i)) - np.repeat(sizes.cumsum() - sizes, sizes)
        return i, left[i] + offset * STEP

    i, t = map(
        np.concatenate, zip(expand(r.arrival, r.release), expand(r.release, r.end), strict=True)
    )
    progress = np.clip(t - start[i], 0, r.duration[i])
    charging = (progress > 0) & (progress < r.duration[i])
    label = np.where(
        charging, CONTINUE, np.where((t == start[i]) & (r.duration[i] > 0), START, HOLD)
    )
    ready, free = counts(r, start)
    key = t, r.s[i]
    choose = (
        (t >= r.release[i]) & (t <= start[i]) & (r.duration[i] > 0) & r.open[key] & (free[key] > 0)
    )
    if np.any((label == START) & ~choose):
        raise ValueError("teacher started without a plug")
    obs = Observations(r)
    x = obs.features(i, t, r.soc[i, progress], charging, ready[key], free[key])
    frame = pd.DataFrame(x, columns=FEATURES)
    frame["residence"] = i
    frame["pack"] = r.pack[i]
    frame["station"] = r.s[i]
    frame["tick"] = t
    frame["graph"] = t // STEP * len(r.capacity) + r.s[i]
    frame["expert"] = label
    frame["choice"] = choose
    frame["complete"] = t + WINDOW <= r.horizon
    # Counterfactual is local to this order. Follow the recorded arrivals and the
    # other plugs, giving a started order priority. Stop at handout or three hours.
    right = np.minimum(t + WINDOW, r.end[i])
    next_open = np.where(r.open & (free > 0), np.arange(r.horizon)[:, None], r.horizon)
    # A hold frees its own plug. If open next step the pack can reclaim it.
    next_open = np.minimum.accumulate(next_open[::-1], axis=0)[::-1]
    other_bad = np.zeros(len(r.ids), bool)
    short = (r.visit >= 0) & (r.target < r.full)
    for v in np.unique(r.visit[short]):
        j = r.ids[r.visit == v]
        if len(j) == 2:
            other_bad[j] = short[j[::-1]]
    for action, name in enumerate(ACTIONS):
        valid = choose if action == START else ~charging if action == HOLD else charging
        plan = start[i].copy()
        if action == START:
            plan[choose] = t[choose]
        if action == HOLD:
            resume = np.minimum(t + STEP, r.horizon - 1)
            later = next_open[resume, r.s[i]]
            reclaim = (
                (start[i] <= resume) & (resume < start[i] + r.duration[i]) & r.open[resume, r.s[i]]
            )
            plan[choose] = np.where(reclaim, resume, later)[choose]
            plan[choose & (t + STEP >= r.horizon)] = r.horizon
        n = np.clip(right - plan, 0, r.duration[i])
        stockout = (r.visit[i] >= 0) & (right == r.end[i]) & ((r.soc[i, n] < r.full) | other_bad[i])
        frame[name + "_wear"] = np.where(valid, r.wear(i, plan, t, right), np.nan)
        frame[name + "_out"] = np.where(valid, stockout.astype(float), np.nan)
    return frame, obs.graph(ready)


def conflicts(frame):
    # Prespecified operational bins. Report coverage so singleton bins cannot hide disagreement.
    x = frame.loc[frame.choice]
    fields = ["soc", "temp", "ready", "free", "p50", "hour", "recent"]
    key = np.floor(x[fields].to_numpy() / [10, 5, 10, 10, 5, 3, 5]).astype(int)
    _, idx = np.unique(key, axis=0, return_inverse=True)
    n = np.bincount(idx)
    starts = np.bincount(idx, weights=x.expert == START)
    mixed = (starts > 0) & (starts < n)
    return dict(
        rows=len(x),
        bins=len(n),
        repeated=int((n > 1).sum()),
        mixed=int(mixed.sum()),
        conflicting_rows=int(n[mixed].sum()),
        minority=int(np.minimum(starts, n - starts).sum()),
    )


def build(folder: Path):
    t0 = perf_counter()
    trace = json.loads((folder / "trace.json").read_text())
    cfg = Settings(**trace["settings"])
    r = Replay(trace)
    start = np.load(folder / "teacher.npy")
    r.check(start)
    frame, (nodes, names) = decisions(r, start)
    frame.to_parquet(folder / "decisions.parquet", index=False, compression="zstd")
    np.savez_compressed(folder / "graphs.npz", nodes=nodes, names=names)
    meta = dict(
        settings=trace["settings"],
        split=cfg.split,
        stations=trace["ids"],
        source="c3c0a5f",
        schema=1,
        rows=len(frame),
        conflicts=conflicts(frame),
        seconds=perf_counter() - t0,
    )
    (folder / "dataset.json").write_text(json.dumps(meta, indent=2))
    print(cfg.key, meta["rows"], meta["conflicts"], flush=True)
