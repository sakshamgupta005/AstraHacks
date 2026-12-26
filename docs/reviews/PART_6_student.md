# Part 6 — held-out MPC decision replay

**Development, implemented and measured offline. Retain MPC.** The charging
student was fast on this machine but proposed 50,044 starts against 94,889 MPC
starts. The large shortfall warrants further work before any live substitution.
Wear and service equivalence are untested. No blind or public claim.

## What was compared

Fit on 702 only (43,091 recorded decisions, 183,638 charging-class rows).
Score on 703 only (43,408 decisions). Both are Codex development seeds.
The 14-day v4 exports use scheduler level 4, MPC on, nudges off, 14,000 packs,
1,852 drivers, 44 stations, common random numbers and the same teacher settings.
See the Part 6 export registration in the local acceptance log. The nominal
time limit is 5 s, with 20 scenarios over 48 quarter-hour slots, INR 60 stockout
cost, zero risk weight and rush lock enabled.

| Held-out development measure | Result |
| --- | ---: |
| Recorded teacher failures | 0 |
| Exact starts by charge duration | 37,753 / 43,408 (86.97%) |
| MPC decisions starting at least one pack | 8,253 |
| Student did nothing on an active MPC decision | 307 / 8,253 (3.72%) |
| Missing / extra starts by charge duration | 46,949 / 2,104 |
| Median recorded teacher solver time | 105.62 ms |
| Student median / p95 / max per station decision | 0.2485 / 0.7853 / 5.4956 ms |
| Student at or above 10 ms | 0 / 43,408 |

A recorded solve requires waiting packs. A successful solve may choose zero
starts. Idle teacher decisions dominate the exact-match measure. Starts are
counts across repeated decisions, not unique packs. The student total is the
teacher total minus missing starts plus extra starts. Teacher timing covers
the solver only. Student timing includes feature building and selecting IDs
on preloaded snapshots. Neither measures a complete live control loop.

## Reproduction

Backtest code b192085 and Antigravity logger cd304be. Run from the repository
root after both local exports finish. Only seed metadata, knob settings and
decision JSONL were used. Antigravity verified export completeness. I checked
each recorded run ID and fallback/start consistency before fitting. The strict
summary flag also reads brain.json, outside this handoff's file allowlist.

    uv run python -m scripts.learn.mpc_student_backtest --train data/mpc_logs/v4_n14000_s702_14d_fit/mpc_decisions.jsonl --test data/mpc_logs/v4_n14000_s703_14d_dev/mpc_decisions.jsonl

The keep rule needs a full paired simulation with wear within one percentage
point of MPC and service passing the registered limits. Offline agreement does
not determine either outcome. Preserve 703 as viewed development data.
