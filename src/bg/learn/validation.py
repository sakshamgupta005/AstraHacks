"""Stage 3 fixed-arrival evaluation. No policy feedback into drivers or data collection."""

import numpy as np

from bg.learn.dataset import FEATURES, Observations
from bg.learn.expert import ACTIONS, HOLD, START, STEP
from bg.learn.value_model import choose, cost, explain


def admissible(baseline, candidate):
    return all(candidate[k] <= baseline[k] for k in ("failed", "partial"))


def select(results):
    """One global gate, never choose the winning policy separately by seed."""
    qualified = []
    for name in ("baseline", "gbt", "gnn"):
        if all(admissible(row["baseline"], row[name]) for row in results):
            qualified.append(name)
    return min(
        qualified,
        key=lambda name: np.mean([row[name]["wear"] / row["baseline"]["wear"] for row in results]),
    )


def accuracy(model, batch):
    """Held-out error on every feasible action with a complete follow-up window."""
    total = np.zeros(3)
    for j in range(0, len(batch.x), 8192):
        b = batch.take(slice(j, j + 8192))
        pred, _ = model.predict(b.x, b.nodes)
        error = pred - b.targets
        total += [
            np.nansum(abs(error[:, :, 0])),
            np.nansum(error[:, :, 1] ** 2),
            np.isfinite(error[:, :, 0]).sum(),
        ]
    return dict(mae=total[0] / total[2], brier=total[1] / total[2], actions=int(total[2]))


def evaluate(r, model):
    """At each observed baseline plug request, allow one five-minute delay.
    No future service checks inside choose(). Rebuild stock and charger queues
    from this candidate's past actions, never from the teacher or baseline stock.
    """
    obs = Observations(r)
    graphs, names = obs.graph(np.zeros_like(r.open, int))
    start = np.full(len(r.ids), r.horizon)
    due = r.release.copy()
    pending = r.duration > 0
    decisions = []
    delayed = 0
    snapshots = []
    last_ready = None
    for t in range(r.horizon):
        if t % STEP and not np.any(pending & (due <= t)):
            continue
        present = (r.arrival <= t) & (t < r.end)
        complete = (start + r.duration <= t) | ((r.duration == 0) & (r.soc[:, 0] >= r.full))
        ready = np.bincount(r.s[present & complete], minlength=len(r.capacity))
        if t % STEP == 0:
            last_ready = ready
        if not np.any(pending & (due <= t)):
            continue
        busy = present & (start < t) & ~complete
        free = r.capacity - np.bincount(r.s[busy], minlength=len(r.capacity))
        available = pending & present & (due <= t) & r.open[t, r.s]
        pending &= r.end > t
        group = []
        for s in np.unique(r.s[available]):
            q = r.ids[available & (r.s == s)]
            group.extend(q[np.argsort(due[q], kind="stable")[: free[s]]])
        if not group:
            continue
        q = np.asarray(group)
        forced = q[due[q] > r.release[q]]
        start[forced] = t
        pending[forced] = False
        i = q[due[q] == r.release[q]]
        if not len(i):
            continue
        s = r.s[i]
        x = obs.features(i, np.full_like(i, t), r.soc[i, 0], np.zeros(len(i)), ready[s], free[s])
        index = t // STEP * len(r.capacity) + s
        nodes = graphs[index]
        for station in np.unique(s):
            others = np.delete(last_ready, station)
            nodes[s == station, 4 : 4 + len(others), 3] = others
        values, _ = model.predict(x, nodes)
        p90 = x[:, FEATURES.index("p90")]
        act = choose(values, ready[s], p90)
        begin = i[act == START]
        start[begin] = t
        pending[begin] = False
        due[i[act == HOLD]] = t + STEP
        delayed += int((act == HOLD).sum())
        snapshots.append((x, nodes, names[index]))
        for j, b in enumerate(i):
            if ready[s[j]] < p90[j] + 2:
                reason = "protect the forecast plus one pair"
            elif values[j, HOLD, 1] > values[j, START, 1]:
                reason = "holding increases predicted risk"
            elif act[j] == HOLD:
                reason = "lower wear at equal or lower predicted risk"
            else:
                reason = "holding has no predicted wear benefit"
            decisions.append(
                dict(
                    tick=t,
                    pack=int(r.pack[b]),
                    station=r.trace["ids"][s[j]],
                    action=ACTIONS[act[j]],
                    reason=reason,
                    ready=int(ready[s[j]]),
                    p90=float(p90[j]),
                    values={
                        ACTIONS[a]: dict(
                            wear=float(values[j, a, 0]),
                            stockout=float(values[j, a, 1]),
                            cost_inr=float(cost(values[j, a, 0])),
                        )
                        for a in (HOLD, START)
                    },
                )
            )
    if snapshots:
        x, nodes, ids = map(np.concatenate, zip(*snapshots, strict=True))
        _, importance = model.predict(x, nodes, explain=True)
        for d, why in zip(decisions, explain(importance, ids), strict=True):
            d.update(why)
    return dict(**r.metrics(start), decisions=len(decisions), delays=delayed), decisions
