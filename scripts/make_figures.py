"""Draw the Day 2 proof figures from figdata.json (written by proof_eval.py).

Needs only matplotlib + json, so it can run under any Python that has matplotlib
(PyPI is unreachable from the project venv on this network):

    C:/Python39/python.exe scripts/make_figures.py data/proof/seed1042 docs/figures
"""

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

BLUE, ORANGE, GREY, RED, GREEN, PURPLE = (
    "#3b6ea8", "#e08a2c", "#9a9a9a", "#c0392b", "#3d9970", "#7d5ba6"
)  # fmt: skip


def calibration(f, out):
    c = f["calibration"]
    fig, ax = plt.subplots(figsize=(6, 5.2), dpi=130)
    ax.scatter(c["truth"], c["est"], s=4, alpha=0.25, color=BLUE, label="one pack")
    ax.plot(c["bin_truth"], c["bin_est"], "o-", color=ORANGE, ms=4, label="mean per 5 % bin")
    hi = max(max(c["truth"]), max(c["est"]))
    ax.plot([0, hi], [0, hi], "--", color=GREY, lw=1, label="perfect (y = x)")
    ax.set_xlabel("true capacity fade over the run (SoH points)")
    ax.set_ylabel("ledger estimate (SoH points)")
    ax.set_title(
        f"Ledger vs hidden truth, per pack (seed {f['seed']})\n"
        f"r = {c['r']:.3f}   R² vs y=x = {c['r2_identity']:.3f}",
        fontsize=10,
    )
    ax.legend(fontsize=8, loc="upper left")
    ax.grid(alpha=0.2)
    fig.tight_layout()
    fig.savefig(out / "calibration.png")
    plt.close(fig)


def split(f, out):
    s = f["split"]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(9, 4.6), dpi=130)
    buckets = ["road", "charger", "shelf"]
    colors = [BLUE, ORANGE, GREEN]
    cols = [("ledger", s["bucket"]), ("truth", s["truth_bucket"])]
    for x, (_, d) in enumerate(cols):
        bottom = 0.0
        for b, col in zip(buckets, colors):  # noqa: B905 (runs on Python 3.9)
            v = d[b] * 100
            a1.bar(x, v, bottom=bottom, color=col, width=0.6, label=b if x == 0 else None)
            a1.text(x, bottom + v / 2, f"{v:.0f}%", ha="center", va="center", fontsize=8,
                    color="white")  # fmt: skip
            bottom += v
    a1.set_xticks(range(len(cols)), [c[0] for c in cols])
    a1.set_ylabel("share of total wear (%)")
    a1.set_title("Where wear happens", fontsize=10)
    a1.legend(fontsize=8, loc="upper right", bbox_to_anchor=(1.0, 1.0))

    owners = ["environment", "policy", "shop", "driver"]
    ocol = [GREY, PURPLE, RED, ORANGE]
    bottom = 0.0
    for o, col in zip(owners, ocol):  # noqa: B905 (runs on Python 3.9)
        v = s["owner"][o] * 100
        a2.bar(0, v, bottom=bottom, color=col, width=0.5, label=f"{o} {v:.1f}%")
        bottom += v
    reasons = sorted(s["reason"].items(), key=lambda kv: -kv[1])
    txt = "\n".join(f"{k}: {v * 100:.1f}%" for k, v in reasons)
    a2.text(0.55, 50, "avoidable, by reason\n(share of total wear)\n\n" + txt, fontsize=8,
            va="center")  # fmt: skip
    a2.set_xlim(-0.5, 1.9)
    a2.set_xticks([0], ["ledger"])
    a2.set_title("Who owns it (baseline policy)", fontsize=10)
    a2.legend(fontsize=8, loc="lower right")
    fig.suptitle(f"Wear split, {f['days']:g} days, baseline policy (seed {f['seed']})", fontsize=11)
    fig.tight_layout()
    fig.savefig(out / "wear_split.png")
    plt.close(fig)


def detection(f, out):
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 4), dpi=130)
    for ax, key, val, title, ylab in (
        (a1, "shops", "shop_rs_per_swap", "Shops: shop-caused avoidable INR per swap",
         "INR per swap"),
        (a2, "drivers", "ratio", "Drivers: avoidable wear per km vs peer median",
         "ratio to peer median"),
    ):  # fmt: skip
        d = f[key]
        order = sorted(range(len(d[val])), key=lambda i: -d[val][i])
        ys = [d[val][i] for i in order]
        cs = [RED if d["planted"][i] else GREY for i in order]
        ax.bar(range(len(ys)), ys, color=cs, width=1.0)
        ax.set_title(title + "\n(red = planted bad actor; worst on the left)", fontsize=9)
        ax.set_xlabel("rank")
        ax.set_ylabel(ylab)
        if key == "drivers":
            ax.set_xlim(-5, min(len(ys), 1500))
    fig.tight_layout()
    fig.savefig(out / "detection.png")
    plt.close(fig)


def main():
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    dst.mkdir(parents=True, exist_ok=True)
    f = json.loads((src / "figdata.json").read_text())
    calibration(f, dst)
    split(f, dst)
    detection(f, dst)
    print("wrote", sorted(p.name for p in dst.glob("*.png")))


if __name__ == "__main__":
    main()
