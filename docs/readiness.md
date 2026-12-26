# Readiness

Updated every session. Every capability carries one label: **Implemented and measured**,
**Implemented but unvalidated**, or **Proposed**. Last update: Session 12 (2026-12-21).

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
| Overnight planner with reserve dial | Implemented and measured (development) | Session 10: at N_min level 3 passes the old service guardrail (34.8 % wear cut; provisional, being re-scored under the Session 11 driver-minutes rule); level 4 fails after 3 fix attempts; 1.25x N_min: no level passes. **No full configuration has passed a registered blind test yet** |
| Service guardrail fixes (rush floor, partial headroom, per-station risk) | Implemented and measured: **all fail at level 4** | Session 10 attempts 1-3; flags default off |
| Brain rule pack (shield, B1-B3, B6, B11), lost-demand flag, scenario API | Implemented but unvalidated | Flags default off; smokes only; Session 11 ablation registered |
| Scenario-MPC brain (Lane A) | Implemented but unvalidated | Flag `mpc` default off; crash check only; Session 11 registered |
| World v3 (real Battery Smart sites, TomTom traffic, OSM transit) | Implemented but unvalidated | Behind `world.version: v3` (default v2); before/after test registered, not run |
| Nudge engine (offers, bookings, standing slots, coin taper, late detection) | Implemented and measured (development) | Session A: service gain at about 1 point of wear |
| Hidden-truth wall test | Implemented and measured | `tests/test_hidden_truth.py` |
| Snapshot-and-branch (save/restore world, hand-over to a Guardian arm) | Implemented and measured | Session 12: restore + N days = uninterrupted run, exact (3 seeds v2, 1 v4; tests/test_snapshot.py). Merged to `main` (`459e29d`) |
| Warm-up library, Hyperband screening, champion-vs-challenger loop | Implemented but unvalidated | Session 12: 20 v4 snapshots built (`14,000` and `17,500` packs, seeds `43–52`, `K = 7 d`, 242 MB; `20/20` pass `is_ready` sidecar/settings check; restore/handover verified, `fc.days = 7`). `warmup_k.py` now reports `UNSETTLED` cleanly; `warmup_library.py` propagates worker failures. Screening round 1 blocked until `K` is rechecked on longer (≥ 14–21 d) v4 baselines. Screening is never a claim |
| Fleet right-sizing (packs per driver per policy) | Proposed | ADR 027, registered; runs after the v4 blind test |
| Shared reserve across shops | Implemented and measured: **no gain** (−0.3 to +0.8 %) | Kept off (Session A) |
| Reactive shop compliance | Implemented and measured: **fails the partial rule at every level** | A primary case from Part 2 on; compensation pool (Part 4) is the fix to test |
| Storage-charge effect (Schimpe 2018) | Implemented but unvalidated | `docs/degradation_validation.md`: plan written; data must be downloaded by the user |
| Fraud radar (B6), stock moves (B7) | Implemented but unvalidated | Written, not wired into the world; blind test not run |
| Battery-age routing | **Dropped** (Session 9) | Only moves wear between packs |
| Graph / network forecast, fulfilment model, what-if planner, learned policy, persona registry, audit mode | Proposed | Session 9 Parts 3-7 |
| Two-year physics projection, year world | Proposed | — |

## Not ready to show
- **No full configuration has passed a registered blind test yet.** All Session 10 numbers
  are development (tuning seeds 43-52).
- Level 4 (35.4 %): fails the service guardrail; superseded by level 3 at N_min.
- Any headline number: none rests on the realistic world plus a blind test.
- Money in INR per year: no year world. Per-month figures are 21-day runs scaled by 30/21 for this 44-station slice (development, claims.md).
- **Every Guardian number is SUPERSEDED (Session 11): W3 hidden-truth leak (Guardian read hidden shop availability) + review bugs; see docs/reports/code_review_1.md.** Nothing is pitchable until the fixed code, calibration v4 and a registered blind test.
- Service verdicts from the old guardrail rule (level 3 at N_min, level 2 at 1.5x) are provisional: that rule passes a policy equal to baseline about 25 % of the time; re-scored under the Session 11 driver-minutes rule.
