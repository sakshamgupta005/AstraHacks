"""Warm-up story figures from a twin demo recording (needs only matplotlib + json):

    C:/Python39/python.exe scripts/warmup_figures.py demo/recordings/full docs/figures/warmup
"""

import gzip
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402


def main(rec_dir: str, out_dir: str) -> None:
    with gzip.open(Path(rec_dir) / "guardian.json.gz", "rt", encoding="utf-8") as f:
        g = json.load(f)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    lr = g["learning"]
    days = [d for d in lr["days"] if d["mae"] is not None]
    x = [d["day"] for d in days]
    fig, ax = plt.subplots(figsize=(7, 3.6))
    ax.plot(x, [d["mae"] for d in days], marker="o", color="#2a6fdb", label="P50 error (MAE)")
    ax.set_xlabel("warm-up day")
    ax.set_ylabel("swaps per station-hour")
    ax2 = ax.twinx()
    ax2.plot(x, [d["p90_coverage"] for d in days], marker="s", color="#d9822b",
             label="P90 coverage")
    ax2.axhline(0.9, color="#d9822b", lw=0.8, ls="--")
    ax2.set_ylabel("share of hours at or below P90")
    ax2.set_ylim(0.5, 1.0)
    fig.legend(loc="lower center", ncol=2, frameon=False)
    ax.set_title("The forecaster learns during the warm-up (next hour, every station)")
    fig.tight_layout(rect=(0, 0.08, 1, 1))
    fig.savefig(out / "learning_curve.png", dpi=130)

    ids = [s["id"] for s in g["stations"]]
    i = ids.index(g["closure"]["neighbour_id"])
    W = g["warmup_days"]
    fig, axs = plt.subplots(1, 2, figsize=(9, 3.4), sharey=True)
    for ax, d in zip(axs, (2, W)):
        rows = lr["hourly"].get(str(d), [])
        ax.bar([r[0] for r in rows], [r[2][i] for r in rows], color="#cfd8e3", label="actual")
        ax.plot([r[0] for r in rows], [r[1][i] for r in rows], color="#2a6fdb", label="forecast")
        ax.set_title(f"warm-up day {d}")
        ax.set_xlabel("hour of day")
    axs[0].set_ylabel(f"swaps per hour at {ids[i]}")
    axs[0].legend(frameon=False)
    fig.tight_layout()
    fig.savefig(out / "day2_vs_last.png", dpi=130)
    print("wrote", out)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
