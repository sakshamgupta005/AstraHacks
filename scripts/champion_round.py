"""Session 12 Part A: champion vs challenger, one round at a time.

    # 1. screen challengers from snapshots (scripts/screen.py run --study r1 ...), then
    uv run python scripts/champion_round.py propose --round 1 --study r1 --top 3 \
        --packs 10000 --seeds 43 44 45 46 47 48 49 50 51 52
    # 2. run the jobs it writes (scripts/run_jobs.sh data/champion/r1/jobs.txt), then
    uv run python scripts/champion_round.py decide --round 1

Survivors of the screening (complete at the last rung, best objective) get full development
runs from day 1 (v4, CRN, stock by demand, 21 d) next to the champion and the baseline on
the same seeds. A challenger becomes champion only if (a) its paired objective beats the
champion's (mean over seeds > 0) and (b) it passes the registered service guardrail vs the
baseline (driver-minutes margin + failed-visit cap, upper 95 % bounds). Every candidate of
every round is logged in docs/champion_log.md. Development numbers, never claims.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import yaml

sys.path.insert(0, str(Path(__file__).parent))
from bg.common.config import project_root  # noqa: E402

CH = project_root() / "config" / "champion.yaml"
LOG = project_root() / "docs" / "champion_log.md"
ROOT = Path("data/champion")


def probe_cmd(name: str, seed: int, packs: int, days: float, out: Path, sets=None) -> str:
    c = "uv run python scripts/part1_probe.py --world-version v4 --crn --stock-by-demand"
    c += f" --seed {seed} --batteries {packs} --drivers 1852 --stations 44 --days {days:g}"
    if sets is not None:  # Guardian arm: level 0 = knobs only from --set, full nudges
        c += " --policy scheduler --level 0 --nudges full"
        c += "".join(f" --set {kv}" for kv in sets)
    return c + f" --out {(out / f'{name}_{seed}').as_posix()}"


def propose(a) -> None:
    import optuna

    import screen as S

    st = S.make_study(a.study)
    done = [
        t
        for t in st.trials
        if t.state == optuna.trial.TrialState.COMPLETE and not t.user_attrs.get("champion")
    ]
    done.sort(key=lambda t: -t.value)
    pick = done[: a.top]
    ch = yaml.safe_load(CH.read_text("utf-8"))
    out = ROOT / f"r{a.round}"
    out.mkdir(parents=True, exist_ok=True)
    cands = {
        "round": a.round,
        "study": a.study,
        "packs": a.packs,
        "seeds": a.seeds,
        "days": a.days,
        "champion": ch,
        "challengers": [
            {"name": f"c{t.number}", "sets": t.user_attrs["sets"], "screen_inr_day": t.value}
            for t in pick
        ],
    }
    (out / "candidates.json").write_text(json.dumps(cands, indent=1), "utf-8")
    jobs = []
    for s in a.seeds:
        jobs.append(probe_cmd("base", s, a.packs, a.days, out))
        jobs.append(probe_cmd("champ", s, a.packs, a.days, out, ch["sets"]))
        jobs += [
            probe_cmd(c["name"], s, a.packs, a.days, out, c["sets"]) for c in cands["challengers"]
        ]
    (out / "jobs.txt").write_text("\n".join(jobs) + "\n", "utf-8")
    print(f"{len(pick)} challengers, {len(jobs)} full runs -> {out / 'jobs.txt'}")


def objective(b: dict, g: dict, ci: float, price: float, eol: float, rpm: float) -> float:
    """Part 4 objective for one seed (INR over the run), terminal-corrected wear."""
    import s10_report as R
    import s11_report as Q

    pg = g["probe"]
    wg = g["truth_wear"] + R.corr(b, g, pg["end_kwh_shelf"], pg["end_ready"])
    saved = (b["truth_wear"] - wg) * price / eol
    dmin = (Q.dmin(g) - Q.dmin(b)) * g["drivers"] * g["days"]
    return saved - dmin * rpm - g.get("nudges", {}).get("coins_paid", 0) * ci


def decide(a) -> None:
    import s10_report as R
    import s11_report as Q

    out = ROOT / f"r{a.round}"
    cands = json.loads((out / "candidates.json").read_text("utf-8"))
    scr = yaml.safe_load((project_root() / "config" / "tuning_space.yaml").read_text("utf-8"))
    sc = scr["screening"]
    ci = R.coin_inr()
    load = lambda n, s: json.loads((out / f"{n}_{s}" / "meta.json").read_text("utf-8"))  # noqa: E731
    seeds = [s for s in cands["seeds"] if (out / f"base_{s}" / "meta.json").exists()]
    args = (ci, sc["pack_price_rupees"], sc["eol_points"], sc["driver_rupees_per_min"])
    base = {s: load("base", s) for s in seeds}
    j_ch = np.array([objective(base[s], load("champ", s), ci, *args[1:]) for s in seeds])
    rows, best = [], None
    for c in cands["challengers"]:
        ok_s = [s for s in seeds if (out / f"{c['name']}_{s}" / "meta.json").exists()]
        g = {s: load(c["name"], s) for s in ok_s}
        jc = np.array([objective(base[s], g[s], ci, *args[1:]) for s in ok_s])
        d_j = jc - j_ch[[seeds.index(s) for s in ok_s]]
        dd = np.array([Q.dmin(g[s]) - Q.dmin(base[s]) for s in ok_s])
        df = np.array(
            [100 * (g[s]["probe"]["fail_rate"] - base[s]["probe"]["fail_rate"]) for s in ok_s]
        )
        guard, up = Q.dm_verdict(dd, df)
        wins = bool(len(ok_s) == len(seeds) and d_j.mean() > 0)
        rows.append((c, len(ok_s), jc.mean(), d_j.mean(), up, R.upper(df), guard, wins))
        if wins and guard and (best is None or d_j.mean() > best[1]):
            best = (c, d_j.mean())
    lines = [
        f"\n## Round {a.round} ({len(seeds)} seeds, {cands['packs']} packs, {cands['days']} d, "
        f"study {cands['study']}; development, not a claim)",
        f"Champion before: {cands['champion']['label']}; objective "
        f"{j_ch.mean():,.0f} INR per run (mean over seeds).",
        "",
        "| challenger | seeds | objective INR/run | vs champion | d driver-min up95 | "
        "d failed pt up95 | guardrail | wins | knobs |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for c, n, jm, dj, up, upf, guard, wins in rows:
        lines.append(
            f"| {c['name']} | {n} | {jm:,.0f} | {dj:+,.0f} | {up:+.3f} | {upf:+.3f} | "
            f"{'PASS' if guard else 'fail'} | {'yes' if wins else 'no'} | {' '.join(c['sets'])} |"
        )
    if best:
        c = best[0]
        new = {
            "round": a.round,
            "label": f"round {a.round} challenger {c['name']}",
            "nudges": "learn",
            "sets": [*c["sets"], "nudge.habits=1"],
        }
        CH.write_text(yaml.safe_dump(new, sort_keys=False), "utf-8")
        lines.append(f"\n**New champion: {c['name']}** (config/champion.yaml updated).")
    else:
        lines.append("\nChampion kept: no challenger both beat it and passed the guardrail.")
    if not LOG.exists():
        LOG.write_text(
            "# Champion log (Session 12 Part A)\n\nEvery round of champion vs challenger. "
            "Development seeds; never a claim.\n",
            "utf-8",
        )
    with LOG.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["propose", "decide"])
    ap.add_argument("--round", type=int, required=True)
    ap.add_argument("--study")
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--packs", type=int)
    ap.add_argument("--seeds", type=int, nargs="+", default=list(range(43, 53)))
    ap.add_argument("--days", type=float, default=21)
    a = ap.parse_args()
    (propose if a.cmd == "propose" else decide)(a)


if __name__ == "__main__":
    main()
