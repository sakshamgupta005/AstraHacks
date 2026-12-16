"""B2 price-learning figure (harness: compares Guardian's belief with the hidden truth).

    python scripts/learn_b2_fig.py data/sim_v2/partb 43 44 ... 52
Left: five example drivers (most offers, seed = first given), belief median and 90 % band
by day vs the hidden price. Right: all seeds, median error |log(estimate / truth)| by
day for drivers with at least one answer, and testing coins per week.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402


def main(root: Path, seeds: list[int]) -> None:
    d0 = root / f"s{seeds[0]}"
    b = np.load(d0 / "belief_daily.npz")
    truth = np.load(d0 / "truth_price.npy")
    n_obs = b["n_obs"][-1]
    ex = np.argsort(-n_obs)[:5]
    fig, ax = plt.subplots(1, 3, figsize=(15, 4.2))
    cols = plt.cm.tab10(np.arange(5))
    for c, dv in zip(cols, ex, strict=True):
        ax[0].fill_between(b["day"], b["q05"][:, dv], b["q95"][:, dv], color=c, alpha=0.15)
        ax[0].plot(
            b["day"], b["q50"][:, dv], color=c, lw=2, label=f"driver {dv} ({n_obs[dv]} answers)"
        )
        ax[0].axhline(truth[dv], color=c, ls="--", lw=1)
    ax[0].set_yscale("log")
    ax[0].set_xlabel("day")
    ax[0].set_ylabel("price, coins per minute asked")
    ax[0].set_title(f"Belief (line, 90 % band) vs hidden price (dashed), seed {seeds[0]}")
    ax[0].legend(fontsize=7)
    err_rows, prior_rows, weeks = [], [], {}
    for s in seeds:
        d = root / f"s{s}"
        bb = np.load(d / "belief_daily.npz")
        tr = np.load(d / "truth_price.npy")
        seen = bb["n_obs"][-1] > 0
        e = np.abs(np.log(bb["q50"][:, seen] / tr[seen]))
        err_rows.append(np.median(e, axis=1))
        prior_rows.append(np.median(np.abs(np.log(bb["q50"][0, seen] / tr[seen]))))
        m = json.loads((d / "meta.json").read_text())
        for w, c in m["nudges"]["testing_coins_by_week"].items():
            weeks.setdefault(int(w), []).append(c)
    L = min(len(r) for r in err_rows)
    E = np.array([r[:L] for r in err_rows])
    ax[1].plot(np.arange(L), E.mean(0), color="k", lw=2, label="mean over seeds")
    ax[1].fill_between(np.arange(L), E.min(0), E.max(0), color="k", alpha=0.15, label="range")
    ax[1].set_xlabel("day")
    ax[1].set_ylabel("median |log(estimate / truth)|")
    ax[1].set_title("Price error, drivers with at least one answer")
    ax[1].legend(fontsize=8)
    wk = sorted(weeks)
    ax[2].bar([f"week {w + 1}" for w in wk], [np.mean(weeks[w]) for w in wk], color="#4c72b0")
    for i, w in enumerate(wk):
        ax[2].errorbar(
            i,
            np.mean(weeks[w]),
            yerr=[[np.mean(weeks[w]) - min(weeks[w])], [max(weeks[w]) - np.mean(weeks[w])]],
            color="k",
            capsize=4,
        )
    ax[2].set_ylabel("testing coins (fleet, mean over seeds)")
    ax[2].set_title("Testing spend per week")
    fig.tight_layout()
    out = Path("docs/figures/b2_price_learning.png")
    fig.savefig(out, dpi=110)
    print("saved", out)
    print("error by day (mean over seeds):", np.round(E.mean(0), 3).tolist())
    print(
        "testing coins by week, mean (range):",
        {w + 1: (round(float(np.mean(weeks[w]))), min(weeks[w]), max(weeks[w])) for w in wk},
    )
    for dv in ex:
        print(
            f"driver {dv}: truth {truth[dv]:.1f}, day0 {b['q50'][0, dv]:.1f}, "
            f"last {b['q50'][-1, dv]:.1f} [{b['q05'][-1, dv]:.1f}-{b['q95'][-1, dv]:.1f}], "
            f"answers {n_obs[dv]}"
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]), [int(x) for x in sys.argv[2:]])
