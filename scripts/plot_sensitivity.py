"""Plot docs/figures/sensitivity.json -> docs/figures/sensitivity.png (Python 3.9 + matplotlib).

C:/Python39/python.exe scripts/plot_sensitivity.py
"""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

FIG = Path(__file__).resolve().parents[1] / "docs" / "figures"


def main():
    data = json.loads((FIG / "sensitivity.json").read_text())
    rows = [r for r in data["rows"] if r["group"] != "reference"]
    groups = []
    for r in rows:
        if r["group"] not in groups:
            groups.append(r["group"])
    fig, axes = plt.subplots(1, len(groups), figsize=(3.1 * len(groups), 3.6), sharey=True)
    for ax, g in zip(axes, groups):  # noqa: B905 (runs on Python 3.9)
        rs = [r for r in rows if r["group"] == g]
        x = range(len(rs))
        ax.bar(x, [r["wear_reduction_pct"] for r in rs], color="#3b6ea8", width=0.6)
        for i, r in enumerate(rs):
            ax.text(
                i,
                r["wear_reduction_pct"] + 0.5,
                f"{r['wear_reduction_pct']:.0f}%",
                ha="center",
                fontsize=8,
            )
            p = r["partial_swaps_scheduler"]
            ax.text(i, 1.0, f"partial\n{p}", ha="center", fontsize=6.5, color="white")
        ax.set_xticks(list(x))
        ax.set_xticklabels(
            [r["case"].split(":")[0].split(" (")[0] for r in rs],
            rotation=30,
            ha="right",
            fontsize=7.5,
        )
        ax.set_title(g, fontsize=9)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].set_ylabel("wear reduction vs baseline (%)")
    fig.suptitle("Sensitivity of the wear reduction — " + data["note"], fontsize=8.5)
    fig.tight_layout()
    fig.savefig(FIG / "sensitivity.png", dpi=150)
    print("wrote", FIG / "sensitivity.png")


if __name__ == "__main__":
    main()
