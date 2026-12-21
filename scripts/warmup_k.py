"""Session 12 Part A: warm-up length K by Welch's method (rule: acceptance log, S12 note 1).

    uv run python scripts/warmup_k.py data/sim_v2/s11/prof/a_43 ... [--png out.png]

Per seed: daily increments of truth wear and failed visits (stranded + partial), and packs
at stations at each local midnight; mean over seeds; centred 3-day moving average.
K = first day from which every smoothed metric stays within +/-10 % of its mean over the
last 7 days, minimum 3.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

TOL, LAST, K_MIN = 0.10, 7, 3


def series(run: Path) -> dict[str, np.ndarray]:
    d = json.loads((run / "meta.json").read_text(encoding="utf-8"))["daily"]
    cum = lambda k: np.array([x[k] for x in d], float)  # noqa: E731
    return {
        "wear": np.diff(cum("wear")),
        "failed": np.diff(cum("stranded") + cum("partial")),
        "stock": np.array([sum(x["stock"]) for x in d], float)[1:],
    }


def smooth(x: np.ndarray) -> np.ndarray:
    m = np.convolve(x, np.ones(3) / 3, mode="same")
    m[0], m[-1] = x[:2].mean(), x[-2:].mean()  # edges: 2-day means
    return m


def pick_k(runs: list[Path]) -> tuple[int, dict]:
    ss = [series(r) for r in runs]
    n = min(len(s["wear"]) for s in ss)
    k, curves = K_MIN, {}
    for key in ("wear", "failed", "stock"):
        m = smooth(np.mean([s[key][:n] for s in ss], axis=0))
        level = m[-LAST:].mean()
        ok = np.abs(m - level) <= TOL * abs(level)
        first = next(i for i in range(n) if ok[i:].all())  # index i = day i+1 -> i+2
        k = max(k, first + 1)  # increments start after the first midnight: +1 day
        curves[key] = m
    return k, curves


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--png")
    a = ap.parse_args()
    k, cur = pick_k([Path(r) for r in a.runs])
    for key, m in cur.items():
        print(key, " ".join(f"{x:.4g}" for x in m))
    print(f"K = {k} days ({len(a.runs)} seeds)")
    if a.png:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, axs = plt.subplots(1, 3, figsize=(12, 3.2))
        for ax, (key, m) in zip(axs, cur.items(), strict=True):
            ax.plot(np.arange(2, len(m) + 2), m, marker=".")
            ax.axvline(k, color="grey", ls="--")
            ax.set_title(f"{key} (3-day mean over seeds)")
            ax.set_xlabel("day")
        fig.suptitle(f"Warm-up: K = {k} days (Welch, +/-{TOL:.0%} of last {LAST} days)")
        fig.tight_layout()
        fig.savefig(a.png, dpi=120)


if __name__ == "__main__":
    main()
