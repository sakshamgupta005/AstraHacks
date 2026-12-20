"""Paired validation, with every seed required, including service regressions."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np
from scipy.stats import t
from scripts.part1_report import corr, load

from bg.learn.imitation import load as predictor

VALIDATION = range(50000, 50020)
ARMS = (
    "baseline",
    "rule",
    "teacher",
    "clone",
    "clone_lock",
    "trees",
    "trees_lock",
    "graph",
    "graph_lock",
)


def record(root, seed, arm):
    folder = root / str(seed)
    b = load(folder / "baseline")
    path = folder / arm
    m = load(path)
    stats = json.loads((path / "result.json").read_text())
    for k in ("seed", "days", "start", "batteries", "drivers", "stations", "city", "world"):
        if m[k] != b[k]:
            raise ValueError(f"unpaired {k}")
    if m["seed"] != seed or stats["tick"] != 300 or m["days"] != 2 or m["batteries"] != 8000:
        raise ValueError("invalid validation setting")
    p = m["probe"]
    adjustment = corr(b, m, p["end_kwh_shelf"], p["end_ready"])
    raw = 100 * (1 - m["truth_wear"] / b["truth_wear"])
    row = dict(
        seed=seed,
        arm=arm,
        seconds=stats["seconds"],
        raw=raw,
        restore=adjustment,
        cut=raw - 100 * adjustment / b["truth_wear"],
        failed=p["failed_visits"],
        partial=m["partial_swaps"],
        packs=m["swaps"],
        visits=p["visits"],
        rate=1000 * m["partial_swaps"] / m["swaps"],
        raw_warmup=100 * (1 - m["daily"][0]["wear"] / b["daily"][0]["wear"]),
        raw_after=100
        * (
            1
            - (m["truth_wear"] - m["daily"][0]["wear"]) / (b["truth_wear"] - b["daily"][0]["wear"])
        ),
        end_ready=p["end_ready"],
        starts=stats.get("starts", 0),
        model_starts=stats.get("model_starts", 0),
        shield_starts=stats.get("shield_starts", 0),
        rush=0,
        below_baseline=0,
        below_cover=0,
    )
    if arm != "baseline":
        with np.load(path / "slots.npz") as z, np.load(folder / "baseline/history.npz") as tape:
            # Scheduler refreshes on ticks 1, 3, ... . History activates after local midnight.
            ready = z["x"][:, :, 0]
            indices = np.arange(0, len(tape["stock"]), 2)[-len(ready) :]
            if not np.array_equal(ready, z["stock"][indices]):
                raise ValueError("misaligned rush audit")
            mask = z["rush"]
            cover = z["shield"] if arm not in ("rule", "teacher") else z["x"][:, :, 15]
            row.update(
                rush=int(mask.sum()),
                below_baseline=int((mask & (ready < tape["stock"][indices])).sum()),
                below_cover=int((mask & (ready < cover)).sum()),
            )
    return row


def upper(delta):
    return delta.mean() + t.ppf(0.95, len(delta) - 1) * delta.std(ddof=1) / np.sqrt(len(delta))


def summarize(rows):
    def values(arm, key):
        subset = [r for r in rows if r["arm"] == arm]
        if [r["seed"] for r in subset] != list(VALIDATION):
            raise ValueError("missing or duplicate paired world")
        return np.array([r[key] for r in subset])

    result = {}
    for arm in dict.fromkeys(r["arm"] for r in rows):
        s = {k: float(values(arm, k).mean()) for k in ("cut", "raw", "failed", "partial", "rate")}
        s.update({k: int(values(arm, k).sum()) for k in ("rush", "below_baseline", "below_cover")})
        for key in ("failed", "partial", "rate"):
            delta = values(arm, key) - values("baseline", key)
            s[key + "_upper"] = float(upper(delta))
            s[key + "_worse"] = int((delta > 0).sum())
        gap = values(arm, "cut") - values("rule", "cut")
        s["gap"] = float(gap.mean())
        s["wins"] = int((gap >= 0).sum())
        s["pass"] = bool(
            arm not in ("baseline", "teacher", "rule")
            and s["gap"] >= 2
            and max(s[k + "_upper"] for k in ("failed", "partial", "rate")) <= 0
        )
        result[arm] = s
    return result


def clone_check(root):
    rows = [record(root, i, a) for i in VALIDATION for a in ["baseline", "rule", "clone"]]
    scores = summarize(rows)
    if abs(scores["clone"]["gap"]) > 3:
        raise ValueError("rule clone missed the wear gate")
    return scores


def agreement(root, name, source):
    model = predictor(root, name)
    observed = []
    predicted = []
    for seed in VALIDATION:
        with np.load(root / str(seed) / source / "slots.npz") as z:
            x = z["x"]
            ok = (x[:, :, 2] > 0) & (x[:, :, 3] > 0)
            y = z["y"]
            pred = np.array([model(frame, z["adj"]) for frame in x])
            observed.extend(y[ok])
            predicted.extend(np.rint(np.clip(pred, 0, x[:, :, 2]))[ok])
    y, p = np.array(observed), np.array(predicted)
    return dict(
        eligible=len(y),
        exact=float((y == p).mean()),
        binary=float(((y > 0) == (p > 0)).mean()),
        start_recall=float((p[y > 0] > 0).mean()),
        always_hold=float((y == 0).mean()),
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path("data/closed"))
    ap.add_argument("arms", nargs="*", default=list(ARMS))
    a = ap.parse_args()
    rows = [record(a.root, i, arm) for i in VALIDATION for arm in a.arms]
    scores = summarize(rows)
    for name, src in [("clone", "rule"), ("trees", "teacher"), ("graph", "teacher")]:
        if name in scores:
            scores[name]["agreement"] = agreement(a.root, name, src)
    with (a.root / "paired.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (a.root / "scores.json").write_text(json.dumps(scores, indent=2))
    for k, v in scores.items():
        print(k, {key: round(n, 4) if isinstance(n, float) else n for key, n in v.items()})


if __name__ == "__main__":
    main()
