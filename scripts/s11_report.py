# ruff: noqa: E501
"""Session 11 report helpers: CRN A/A, power, guardrail under the registered rule.

uv run python scripts/s11_report.py aa          # CRN A/A + paired SDs + power
uv run python scripts/s11_report.py sd          # driver-minutes paired SD and power
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from scipy import stats

sys.path.insert(0, "scripts")
import s10_report as R  # noqa: E402

CRN = "data/sim_v2/s11/crn"


def diffs(P) -> tuple[np.ndarray, np.ndarray, float]:
    ci = R.coin_inr()
    rows = [R.row(b, g, ci) for _, b, g in P]
    dp = np.array([r["d_part1k"] for r in rows])
    df = np.array([r["d_fail_pp"] for r in rows])
    return dp, df, float(np.mean([r["part_b"] for r in rows]))


def power(sd_p, sd_f, n, lim_p, lim_f, ni: bool, sims=40000, seed=0) -> float:
    """P(pass) for a policy whose true paired difference is 0. Old rule: mean <= 0 or upper
    <= limit; non-inferiority (ni): upper <= margin only."""
    rng = np.random.default_rng(seed)
    tq = stats.t.ppf(0.975, n - 1)

    def ok(sd, lim):
        if sd == 0:
            return np.ones(sims, bool)
        m = rng.normal(0, sd / np.sqrt(n), sims)
        s = sd * np.sqrt(rng.chisquare(n - 1, sims) / (n - 1))
        up = m + tq * s / np.sqrt(n)
        return (up <= lim) if ni else ((m <= 0) | (up <= lim))

    return float((ok(sd_p, lim_p) & ok(sd_f, lim_f)).mean())


def seeds_for(sd_p, sd_f, lim_p, lim_f, ni, cap=2000) -> int:
    n = 3
    while n < cap and power(sd_p, sd_f, n, lim_p, lim_f, ni) < 0.8:
        n += 1 if n < 40 else max(1, n // 10)
    return n


def verdict(dp, df, lim_p, lim_f, ni: bool) -> tuple[bool, float, float]:
    up, uf = R.upper(dp), R.upper(df)
    if ni:
        return bool(up <= lim_p and uf <= lim_f), up, uf
    return bool((dp.mean() <= 0 or up <= lim_p) and (df.mean() <= 0 or uf <= lim_f)), up, uf


def aa() -> None:
    print(
        "| world | arm | seeds | d partial/1k mean [upper] | SD | d failed (pp) mean [upper] | SD | old rule |"
    )
    print("|---|---|---|---|---|---|---|---|")
    out = {}
    for n in (8000, 10000):
        for arm in ("L0", "L4"):
            P = R.pair(f"n{n}_b", f"{arm}_n{n}_g", g_root=CRN, b_root=CRN)
            dp, df, pb = diffs(P)
            ok, up, uf = verdict(dp, df, 0.5, 0.05, False)
            sp, sf = float(np.std(dp, ddof=1)), float(np.std(df, ddof=1))
            out[n, arm] = (sp, sf, pb)
            print(
                f"| {n:,} | {arm} | {len(P)} | {dp.mean():+.2f} [{up:+.2f}] | {sp:.2f} "
                f"| {df.mean():+.3f} [{uf:+.3f}] | {sf:.3f} | {'PASS' if ok else 'fail'} |"
            )
    print("\nPower for a true difference of 0, paired SDs from L4 vs baseline under CRN:")
    for n in (8000, 10000):
        sp, sf, pb = out[n, "L4"]
        print(
            f"- {n:,}: old rule, 10 seeds {power(sp, sf, 10, 0.5, 0.05, False):.2f}, "
            f"30 seeds {power(sp, sf, 30, 0.5, 0.05, False):.2f}, "
            f"80 % needs {seeds_for(sp, sf, 0.5, 0.05, False)} seeds. "
            f"NI margin {0.05 * pb:.2f} per 1k (5 % of baseline {pb:.1f}): "
            f"80 % needs {seeds_for(sp, sf, 0.05 * pb, 0.05, True)} seeds"
        )


DM = "data/sim_v2/s11/dm"
MARGIN = 0.5  # driver-minutes per driver-day (note 2 rule)
FAIL_MARGIN = 0.15  # failed visits, percentage points: NI cap (note 4, replaces mean <= 0)


def dmin(m: dict) -> float:
    """Driver battery minutes per driver-day: travel + queue (headroom holds included)."""
    v = m["v2"]
    held = v.get("held_return_min", 0.0)  # review H1: hold counted as waiting, not travel
    return (v["travel_min"] - held + v["queue_min"]) / (m["drivers"] * m["days"])


def dm_rows(bp, gp, root=DM, seeds=R.SEEDS):
    P = R.pair(bp, gp, seeds=seeds, g_root=root, b_root=root)
    dd = np.array([dmin(g) - dmin(b) for _, b, g in P])
    dp, df, _ = diffs(P)
    return P, dd, dp, df


def dm_power(sd_m, sd_f=0.0, rho=0.0, n=30, sims=40000, seed=0) -> float:
    """Joint power for a policy truly equal to baseline (reviews S2, S3; note 4 rule):
    upper 95 % bound of d driver-minutes <= MARGIN AND upper 95 % bound of d failed visits
    (pp) <= FAIL_MARGIN; (d minutes, d failed) drawn jointly with correlation rho."""
    rng = np.random.default_rng(seed)
    z = rng.multivariate_normal([0.0, 0.0], [[1.0, rho], [rho, 1.0]], size=(sims, n))
    tq = stats.t.ppf(0.975, n - 1) / np.sqrt(n)
    ok = np.ones(sims, bool)
    for col, sd, lim in ((0, sd_m, MARGIN), (1, sd_f, FAIL_MARGIN)):
        if sd > 0:
            x = z[..., col] * sd
            ok &= x.mean(1) + tq * x.std(1, ddof=1) <= lim
    return float(ok.mean())


def dm_verdict(dd, df) -> tuple[bool, float]:
    """Note 4 rule: both upper 95 % bounds within their margins (df in percentage points)."""
    up = R.upper(dd)
    return bool(up <= MARGIN and R.upper(df) <= FAIL_MARGIN), up


CAVEAT = (
    "Development verdict on tuning seeds 43-52: provisional (metric designed after Session 10, "
    "acceptance log); choosing the best of several levels on the same seeds is biased upward "
    "(review S1). Only the registered blind test corrects for that selection."
)


def verdict_line(label, dd, df, dp, sd_ref=None) -> str:
    """One verdict, always with its power (review S2) and the S1 caveat."""
    ok, up = dm_verdict(dd, df)
    sd_m, sd_f = sd_ref or (float(np.std(dd, ddof=1)), float(np.std(df, ddof=1)))
    rho = float(np.corrcoef(dd, df)[0, 1]) if len(dd) > 2 and np.std(df) > 0 else 0.0
    pw = dm_power(sd_m, sd_f, rho, len(dd))
    return (
        f"| {label} | {len(dd)} | {dd.mean():+.3f} [{up:+.3f}] | {df.mean():+.3f} | "
        f"{dp.mean():+.2f} | {'PASS' if ok else 'fail'} | {pw:.2f} |"
    )


def sd_dm(root=DM) -> None:
    print(
        "| world | arm | seeds | d driver-min/day mean [upper] | SD | d failed (pp) mean | d partial/1k mean | new rule |"
    )
    print("|---|---|---|---|---|---|---|---|")
    sds = {}
    for n in (8000, 10000):
        for arm in ("L3", "L4"):
            P, dd, dp, df = dm_rows(f"n{n}_b", f"{arm}_n{n}_g", root)
            ok, up = dm_verdict(dd, df)
            sds[n, arm] = float(np.std(dd, ddof=1))
            print(
                f"| {n:,} | {arm} | {len(P)} | {dd.mean():+.3f} [{up:+.3f}] | {sds[n, arm]:.3f} "
                f"| {df.mean():+.3f} | {dp.mean():+.2f} | {'PASS' if ok else 'fail'} |"
            )
    sd = float(np.median(list(sds.values())))
    print(f"\nmedian paired SD {sd:.3f} min/driver-day; power (true difference 0, minutes")
    print("part only; the failed-visit cap alone passes ~50 %, see verdict lines):")
    for k in (10, 20, 30):
        print(f"- {k} seeds: {dm_power(sd, 0.0, 0.0, k):.2f}")


def cal(root: str) -> None:
    """Calibration summary per arm (prefix before _<seed>), mean over seeds."""
    import glob
    import json
    from collections import defaultdict

    G = defaultdict(list)
    for f in sorted(glob.glob(f"{root}/*/meta.json")):
        arm = f.replace("\\", "/").split("/")[-2].rsplit("_", 1)[0]
        G[arm].append(json.loads(Path(f).read_text(encoding="utf-8")))
    print(
        "| arm | seeds | e-rick / active day | spread 0/1/2/3/4+ | delivery / active day | ride-hail / active day | packs / driver-day | visits / station-day | failed |"
    )
    print("|---|---|---|---|---|---|---|---|---|")
    for arm, M in G.items():
        vb = [m["visits_by_driver"] for m in M]

        def g(seg, k, vb=vb):
            return np.mean([v[seg][k] for v in vb if seg in v], axis=0)

        sp = " / ".join(f"{100 * x:.0f}" for x in g("erickshaw", "share_0_1_2_3_4plus"))
        print(
            f"| {arm} | {len(M)} | {g('erickshaw', 'per_active_day'):.2f} | {sp} | "
            f"{g('delivery', 'per_active_day'):.2f} | {g('ridehail', 'per_active_day'):.2f} | "
            f"{np.mean([m['swaps'] / (m['drivers'] * m['days']) for m in M]):.2f} | "
            f"{np.mean([m['v2']['visits'] / (m['stations'] * m['days']) for m in M]):.0f} | "
            f"{100 * np.mean([m['probe']['fail_rate'] for m in M]):.2f} % |"
        )


def hourly(root: str, arm: str) -> str:
    import glob
    import json

    h = np.mean(
        [
            json.loads(Path(f).read_text(encoding="utf-8"))["visits_by_driver"]["hourly_share"]
            for f in glob.glob(f"{root}/{arm}_*/meta.json")
        ],
        axis=0,
    )
    return " ".join(f"{i}:{100 * x:.0f}" for i, x in enumerate(h) if x > 0.004)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "cal":
        cal(sys.argv[2])
    elif cmd == "hourly":
        print(hourly(sys.argv[2], sys.argv[3]))
    else:
        {"aa": aa, "sd": sd_dm}[cmd]()
