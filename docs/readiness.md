# Readiness

Updated every session. What can be shown today, what cannot, and what blocks it.
Last update: Session A (2026-12-19).

## Ready
- **Simulated world v2** (5k packs, 30 stations, ~1,000 drivers, 21 days): queues with a
  sourced 2-minute handover, shop reactions, chaos events, life events (day off, plan
  delay), drivers that learn (EWA), late-reservation handoff, weighted routing.
- **Oracle floor** in every run; wear cut reported as a share of the ceiling, whole run
  and steady state (after day 14).
- **Frontier on seeds 43-52** (pass 2, data/sim_v2/sa/pass2.md) with normal/stress
  worlds fixed beforehand; proposed operating point level 4 (see acceptance log).
- **Guardian pieces:** overnight planner with reserve dial and field-team flag, nudge
  engine (offers, bookings, standing slots, coin taper, late detection, readiness check),
  hidden-truth wall test.

## Not ready
- **Operating point not approved:** level 4 is proposed; `config/params.yaml` still holds
  the Session 8 freeze (level 1) until the user reviews it.
- **Reactive shops:** with shops reacting to instructions no level passes the partial-pack
  rule. Needs a decision (accept as a sensitivity, or work on it).
- **Part B blind test (B5-B7)** on never-used seeds 11042-15042: fraud planting and stock
  moves written but not wired into the world. Session B, step 4.
- **Two-year physics projection** (Schimpe 2018) and **year world with monthly shop
  income**: Session B, steps 4-5. Until then no per-month shop claims.
- **Graph demand model:** test only, Session B step 6.
- `docs/claims.md`: rule set in CLAUDE.md; wording to be confirmed by the user.
