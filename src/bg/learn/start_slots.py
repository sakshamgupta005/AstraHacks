"""Stage 3 imitation with an explicit start slot for each observed plug request."""

from dataclasses import dataclass

import numpy as np

from bg.learn.dataset import Observations, counts
from bg.learn.expert import STEP, TICK
from bg.learn.value_model import GraphValues, flatten, graph_net

MAX_SLOTS = 24 * 3600 // (TICK * STEP)


@dataclass(frozen=True)
class Requests:
    features: np.ndarray
    nodes: np.ndarray
    delay_slots: np.ndarray


def teacher_requests(replay, teacher_start):
    """Label releases using the teacher's start slot and its inventory at release."""
    replay.check(teacher_start)
    jobs = replay.ids[(replay.duration > 0) & (replay.release < replay.horizon)]
    tick = replay.release[jobs]
    station = replay.s[jobs]
    ready, free = counts(replay, teacher_start)
    obs = Observations(replay)
    graphs, _ = obs.graph(ready)
    features = obs.features(
        jobs,
        tick,
        replay.soc[jobs, 0],
        np.zeros(len(jobs)),
        ready[tick, station],
        free[tick, station],
    )
    return Requests(
        features,
        graphs[tick // STEP * len(replay.capacity) + station],
        np.minimum((teacher_start[jobs] - tick) // STEP, MAX_SLOTS),
    )


class SlotTrees:
    def fit(self, batch):
        import lightgbm as lgb

        self.model = lgb.LGBMRegressor(
            objective="regression_l1",
            num_leaves=15,
            min_child_samples=40,
            learning_rate=0.1,
            n_estimators=60,
            verbosity=-1,
            n_jobs=2,
            random_state=100,
            deterministic=True,
            force_col_wise=True,
        ).fit(flatten(batch.features, batch.nodes), np.log1p(batch.delay_slots))
        return self

    def predict_slots(self, features, nodes):
        return np.expm1(self.model.booster_.predict(flatten(features, nodes), num_threads=1))


class SlotGraph:
    def fit(self, batch):
        import torch
        from torch.nn import functional as F

        torch.manual_seed(100)
        torch.set_num_threads(2)
        self.model = graph_net((1,))
        self.mean = batch.features.mean(0)
        self.std = np.maximum(batch.features.std(0), 1e-4)
        f, n = self._tensors(batch.features, batch.nodes)
        target = torch.tensor(np.log1p(batch.delay_slots), dtype=torch.float32)
        opt = torch.optim.AdamW(self.model.parameters(), lr=0.004)
        for _ in range(30):
            for i in torch.randperm(len(f)).split(256):
                loss = F.smooth_l1_loss(self.model(f[i], n[i]).squeeze(1), target[i])
                opt.zero_grad()
                loss.backward()
                opt.step()
        self.model.eval()
        return self

    def _tensors(self, features, nodes):
        import torch

        return (
            torch.from_numpy((features - self.mean) / self.std),
            torch.from_numpy(nodes / GraphValues.scale),
        )

    def predict_slots(self, features, nodes):
        import torch

        with torch.no_grad():
            return torch.expm1(self.model(*self._tensors(features, nodes)).squeeze(1)).numpy()


def _delay_slots(model, features, nodes, remaining):
    predicted = np.asarray(model.predict_slots(features, nodes))
    if predicted.shape != (len(features),) or not np.isfinite(predicted).all():
        raise ValueError("start-slot model must provide one finite delay per request")
    return np.rint(np.clip(predicted, 0, min(MAX_SLOTS, remaining))).astype(int)


def evaluate_slots(replay, model):
    """Replay scheduled starts with observed stock protection and physical capacity.

    A request can schedule any release-aligned slot in the next 24 hours. A closed
    shop or busy charger can postpone execution. Low observed stock can bring it
    forward. Visit times affect the replay state and service scoring only.
    """
    r = replay
    obs = Observations(r)
    n_station = len(r.capacity)
    graphs, _ = obs.graph(np.zeros_like(r.open, dtype=int))
    start = np.full(len(r.ids), r.horizon, dtype=int)
    scheduled = start.copy()
    pending = (r.duration > 0) & (r.release < r.horizon)
    last_ready = np.zeros(n_station, dtype=int)
    decisions = []
    for tick in range(r.horizon):
        present = (r.arrival <= tick) & (tick < r.end)
        waiting = pending & present & (r.release <= tick) & ((tick - r.release) % STEP == 0)
        if tick % STEP and not waiting.any():
            continue
        charged = (start + r.duration <= tick) | ((r.duration == 0) & (r.soc[:, 0] >= r.full))
        ready = np.bincount(r.s[present & charged], minlength=n_station)
        if tick % STEP == 0:
            last_ready = ready
        if not waiting.any():
            continue
        free = r.capacity - np.bincount(
            r.s[present & (start < tick) & ~charged], minlength=n_station
        )
        requests = r.ids[waiting & (r.release == tick)]
        if requests.size:
            station = r.s[requests]
            slots = tick // STEP * n_station + station
            features = obs.features(
                requests,
                np.full_like(requests, tick),
                r.soc[requests, 0],
                np.zeros(len(requests)),
                ready[station],
                free[station],
            )
            nodes = graphs[slots]
            for at in np.unique(station):
                nodes[station == at, 4 : 4 + n_station - 1, 3] = np.delete(last_ready, at)
            delay = _delay_slots(model, features, nodes, (r.horizon - 1 - tick) // STEP)
            scheduled[requests] = tick + delay * STEP
            decisions.extend(requests.tolist())

        protect = ready < obs.fields["p90"][tick // STEP] + 2
        eligible = waiting & r.open[tick, r.s] & ((scheduled <= tick) | protect[r.s])
        for station in np.unique(r.s[eligible]):
            jobs = r.ids[eligible & (r.s == station)]
            ranked = jobs[np.argsort(scheduled[jobs], kind="stable")]
            begin = ranked[: max(0, free[station])]
            start[begin] = tick
            pending[begin] = False

    log = [
        dict(
            pack=int(r.pack[i]),
            station=r.trace["ids"][r.s[i]],
            request_tick=int(r.release[i]),
            scheduled_tick=int(scheduled[i]),
            start_tick=int(start[i]) if start[i] < r.horizon else None,
        )
        for i in decisions
    ]
    chosen = np.array(decisions, dtype=int)
    planned_delays = (scheduled[chosen] - r.release[chosen]) // STEP
    return (
        dict(
            **r.metrics(start),
            decisions=len(log),
            scheduled_over_five_minutes=int((planned_delays > 1).sum()),
            max_scheduled_slots=int(planned_delays.max(initial=0)),
            start_later_than_request=int(
                ((start[chosen] > r.release[chosen]) & (start[chosen] < r.horizon)).sum()
            ),
        ),
        log,
    )
