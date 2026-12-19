# ADR 020: Drivers learn like people

Status: accepted (Session A). Simulator realism, hidden from Guardian, every policy.
Values: `ewa.*`, `life.*` (sources). Code: `WorldV2._ewa`, `_choose`, `_life_events`.

- **Station choice:** experience-weighted attraction (Camerer and Ho 1999, Econometrica
  67(4)). Each visit, every shop's attraction decays (phi 0.9, kappa 0, so weighted-average
  learning); the visited shop gets the payoff (good swap 30, partial or long wait 10,
  shut or no pack -10 INR), the others delta 0.5 x the neutral 21 (= 0.7 trust x 30).
  Logit choice over travel time x value of time + attraction + Gumbel noise (scale 10).
  Trust still drives word of mouth (ADR 017).
- **Life events, two mechanisms:** a day off (sick 1 % a day; festival days 35 %) and a
  plan delay (12 % of working days, a stop mid-shift of median 40 min). "Festival / sick /
  errand / police check" are story-log labels only. Festival dates are approximate.
- **Fatigue:** in the last 2 h of a shift detours cost 1.5x and queue patience is 0.6x.
