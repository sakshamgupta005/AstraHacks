"""Smoke run: Guardian wrapped in BrainPolicy, with the Session 9 probes.

    uv run python -m bg.brain.smoke [--flags a,b] [--stockout 60] [--no-alt] [--record] \
        [--mpc-log-dir DIR [--mpc-run-id ID]] -- \
        --seed 43 \
        --batteries 8000 --drivers 1852 --stations 44 --days 7 --stock-by-demand \
        --policy scheduler --level 4 --nudges full --out data/brain/smoke_x

Writes the probe's meta.json plus brain.json (reason-code counts, coverage, q* used).
Evaluation harness only (reads the probe's ground-truth wear); Guardian code never imports it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def main() -> None:
    argv = sys.argv[1:]
    split = argv.index("--") if "--" in argv else len(argv)
    own, rest = argv[:split], argv[split + 1 :]

    def opt(name: str, default: str | None = None) -> str | None:
        return own[own.index(name) + 1] if name in own else default

    flags = {k: True for k in (opt("--flags", "") or "").split(",") if k}
    mpc_log_dir = opt("--mpc-log-dir")
    mpc_run_id = opt("--mpc-run-id")
    if mpc_log_dir is not None and not mpc_run_id and "--out" in rest:
        mpc_run_id = Path(rest[rest.index("--out") + 1]).name
    sys.path.insert(0, str(ROOT / "scripts"))
    import part1_probe as P  # noqa: PLC0415
    import sim_v2_run as R  # noqa: PLC0415
    from bg.brain.pipeline import BrainPolicy  # noqa: PLC0415
    from bg.brain.rules import Costs  # noqa: PLC0415

    held = {}

    def wrap(inner_cls):
        def make(params, *a):
            costs = Costs(
                stockout_rupees=float(opt("--stockout", "60")),
                alt_discount=1.0 if "--no-alt" in own else Costs.alt_discount,
                pack_rupees=float(params("ledger.money.pack_cost_rupees")),
            )
            b = BrainPolicy(
                inner_cls(params, *a),
                params,
                flags,
                costs,
                "--record" in own,
                mpc_log_dir=mpc_log_dir,
                mpc_run_id=mpc_run_id,
            )
            held["b"] = b
            return b

        return make

    R.OvernightScheduler = wrap(R.OvernightScheduler)
    R.BaselinePolicy = wrap(R.BaselinePolicy)
    sys.argv = ["part1_probe.py", *rest]
    P.main()
    out = Path(rest[rest.index("--out") + 1])
    if "b" in held:
        summ = held["b"].brain_summary()
        (out / "brain.json").write_text(json.dumps(summ, indent=1))
        print(json.dumps({k: v for k, v in summ.items() if k != "by_hour"}))


if __name__ == "__main__":
    main()
