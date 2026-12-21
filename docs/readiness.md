# Readiness

Updated every session. Every capability carries one label: **Implemented and measured**,
**Implemented but unvalidated**, or **Proposed**. Last update includes the offline Codex planning and forecasting checks.

## Correction (Session 9, Part 0b)
The standalone planner did **not** pass a registered blind test: Session 7 attempts 1 and 2
both failed (acceptance log). T1 passed only against the frozen-planner comparator. **No
full configuration has yet passed a registered blind test against the baseline.** Earlier
wording in this file that implied otherwise is withdrawn.

## Capabilities

| capability | label | evidence / what blocks it |
|---|---|---|
| Simulated world v2 (queues, shops, chaos, life events, EWA drivers, handoff, weighted routing) | Implemented and measured | Session A; fleet ratio and throughput fixed in Session 9 (ADR 024) |
| Realistic fleet (2.7 packs per driver, ~40 visits per station-day) | Implemented and measured | Session 9 Part 1. The 5,000-pack world fails 34 % of baseline visits (21 d, 10 seeds); N_min = 8,000 packs. Headline world needs the user's decision |
| Oracle ceilings: physical (unlimited chargers) and operational (real charger counts), terminal-corrected | Implemented but unvalidated | `scripts/part1_probe.py`; opening hours not modelled in the operational ceiling |
| Terminal-state correction ("restore" method) | Implemented and measured | `scripts/part1_report.py` |
| Overnight planner with reserve dial | Implemented and measured (development) | Session 10: at N_min level 3 passes the service guardrail (34.8 % wear cut); level 4 fails after 3 fix attempts; 1.25x N_min: no level passes. **No full configuration has passed a registered blind test yet** |
| Service guardrail fixes (rush floor, partial headroom, per-station risk) | Implemented and measured: **all fail at level 4** | Session 10 attempts 1-3; flags default off |
| Brain rule pack (shield, B1-B3, B6, B11), lost-demand flag, scenario API | Implemented but unvalidated | Flags default off; smokes only; Session 11 ablation registered |
| Scenario-MPC brain (Lane A) | Implemented but unvalidated | Flag `mpc` default off; crash check only; Session 11 registered |
| World v3 (real Battery Smart sites, TomTom traffic, OSM transit) | Implemented but unvalidated | Behind `world.version: v3` (default v2); before/after test registered, not run |
| Nudge engine (offers, bookings, standing slots, coin taper, late detection) | Implemented and measured (development) | Session A: service gain at about 1 point of wear |
| Redirect eligibility (battery reserve and opening hours at arrival) and public traffic estimates | Implemented but unvalidated | Hand-authored decision tests in `tests/learn/test_nudge_routing.py`. Paired effects on driver service and wear are pending. |
| Booking availability in immediate redirects | Implemented but unvalidated | Redirects account for active holds at the original shop and at alternatives. Decision tests cover standing slots, relocation, late handoff, extended holds, and release. |
| Look-ahead redirect follow-through and future stock commitments | Implemented but unvalidated | Offers reserve forecast capacity after acceptance. The log distinguishes replies, reported target visits and completed swaps. A grouped calibration backtest is ready for recorded outcomes. |
| Global station-hour demand backtest | Implemented but unvalidated | Rolling one-hour forecasts, separate interval calibration, and two seasonal baselines. Testing used synthetic observations. Evaluation on recorded pack handouts is pending. |
| Joint cluster charging and redirects | Implemented but unvalidated | Offline plan for 3–8 sites with forecast demand, a caller-supplied local service floor, full inbound capacity, posted closures, and charger outages. Live policy integration and paired validation are pending. |
| Station MPC student | Implemented but unvalidated | Learns first-slot starts from the existing MPC on forecast snapshots. The replay compared separate synthetic training and held-out cases. Recorded snapshots and paired policy results are pending. |
| Next-swap timing backtest | Implemented but unvalidated | Six timing windows with explicit no-swap-today labels, live-drain comparison and optional preselected busy days. Verification used synthetic scheduler exports. |
| Read-only station audit | Implemented but unvalidated | Opt-in replay with per-pack high-charge dwell, two causal estimate policies and refusal checks. The paired honesty gate is ready for recorded logs. |
| Hidden-truth wall test | Implemented and measured | `tests/test_hidden_truth.py` |
| Shared reserve across shops | Implemented and measured: **no gain** (−0.3 to +0.8 %) | Kept off (Session A) |
| Reactive shop compliance | Implemented and measured: **fails the partial rule at every level** | A primary case from Part 2 on; compensation pool (Part 4) is the fix to test |
| Storage-charge effect (Schimpe 2018) | Implemented but unvalidated | `docs/degradation_validation.md`: plan written; data must be downloaded by the user |
| Fraud radar (B6), stock moves (B7) | Implemented but unvalidated | Written, not wired into the world; blind test not run |
| Battery-age routing | **Dropped** (Session 9) | Only moves wear between packs |
| Graph / network forecast, what-if planner, live learned policy, persona registry | Proposed | Session 9 Parts 3-7 |
| Two-year physics projection, year world | Proposed | — |

## Not ready to show
- **No full configuration has passed a registered blind test yet.** All Session 10 numbers
  are development (tuning seeds 43-52).
- Level 4 (35.4 %): fails the service guardrail; superseded by level 3 at N_min.
- Any headline number: none rests on the realistic world plus a blind test.
- Money in INR per month: no year world; no low/mid/high price set yet (Part 2).
