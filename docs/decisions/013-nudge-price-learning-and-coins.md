# ADR 013: Learning each driver's price; toolkit guardrails; coin economy

Status: accepted (Session 7, Part B, B2-B4, 16 Dec 2026). Code: `src/bg/learn/`.

## Price learning (B2), in plain language
- Every ask costs the driver some minutes of inconvenience (a detour, a lighter pack that may
  mean an extra stop). His **price** is how many coins per minute he needs before he says yes.
- We keep, for every driver, a belief about that price: a spread of possible values. It
  starts from one population guess (about INR 2 per minute, the published value of a
  working minute) that is deliberately wide.
- Each yes or no updates the belief by Bayes' rule, with a logistic answer model: the
  further the offer is above his price, the likelier a yes; answers are noisy (INR 10 scale).
- To choose an offer we draw one plausible price from his belief and offer enough for a
  70 % yes at that price (Thompson sampling). While the belief is wide the draws vary a lot,
  so offers vary and we learn (explore); as it narrows, offers settle just above his price
  (exploit). An offer made while the belief is wider than 0.5 (log scale) counts as
  **testing spend**.
- The offer names the exact packs (their charge), so the minutes we assume are the minutes
  the driver faces. An earlier version used the target charge instead of the pack handed
  over and learned prices that were too low; fixed before any tuning run.
- Hidden responsiveness is never read; only the harness compares beliefs with it.
- Not worth it: outside testing, no offer is made if its expected coin cost is above the
  value of the ask (Guardian's own estimate).

## Toolkit order and guardrails (B3)
Order: full pack here (no offer), redirect now, look-ahead, 70 % pack (last resort, priced
by charge, no bonus coins). No-cost tools: best-time message, streaks and tiers. Wear tool:
evening pack at the driver's last swap of the day (from 14:00), lighter packs that still
cover his measured ride home + 15 % reserve. Guardrails are code with tests: offers
optional, 15 % on-road reserve, 2 offers per driver per day, coin cost within the running
wear-savings budget, one base swap price for everyone, no coins when the returned pack is
above 60 %.

Wired into the simulator this session: redirect and evening pack. Look-ahead, best-time,
streaks and the 70 % pack exist as toolkit decisions only (B5 wires and measures them).

## Coins (B4)
9 coins = INR 1 off a swap (the main use); cash-out 10 coins = INR 1, slightly worse. The
company's cost of a coin redeemed against a swap is the swap's marginal cost share
(INR 30 of INR 70). Per-driver spend sheet: testing coins, regular coins, coins redeemed
(swap / cash), value returned (Guardian's estimates: wear avoided, stranding avoided,
minutes saved), testing coins per week.

## Amendments (Session 8)
- **Grouped prior:** drivers share information within groups: vehicle type x shift (early /
  mid / late start, learned from telemetry) x registered station (the operator's proxy for
  the home corridor, which it does not know). Each driver's prior is his group's pooled
  estimate, widened by the within-group spread (`nudge.group_sd_within`); his own answers
  move him away from it.
- **Recency:** every stored answer's weight is multiplied by `nudge.forget_per_day` each
  day, so the belief follows a driver whose willingness drifts (ADR 015).
- **Today's context:** the acceptance model (B1) also sees today's drain vs normal, the
  hour and the offer type; each offer logs them.
- **Promises kept:** a redirect is offered only to a station with k + 1 full packs now; a
  look-ahead only when the driver's likely station is short at his expected arrival (T1
  live arrival, P90 demand) and the target's forecast (P50) leaves k + 1 packs then. Broken
  promises are counted (and, in the simulator, disappoint the driver).
- **Evening packs off** (budget share 0) until B5 measures their wear saving. Redirect
  radius 5 km (3 km left most stations without a neighbour). Best-time suggestions wired in.

## Look-ahead offer follow-through

A confirmed booking takes priority over a new look-ahead offer. The offer log records
the driver's reply, estimated distance to the proposed shop, and the first completed
swap observed after acceptance. The observation window follows the offer's usual
expiry, two hours after the estimated swap time. Where the window elapses without a
swap record, the outcome is recorded as `no_swap_observed`. A swap record measures
completed service at a shop. A reported broken promise records a visit to the target
independently of the completed swap outcome. Pending and superseded windows are
censored for later calibration.

Confirmed bookings and accepted look-ahead offers reduce the forecast spare available
to make further offers. Booking holds count from their scheduled start, and look-ahead
acceptances count from their estimated arrival. A completed swap, a reported target visit,
or expiry releases the projected look-ahead demand. Eligibility uses full pack counts.
The charging planner's arrival forecast still weights booking arrivals by observed reliability.
