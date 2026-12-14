# ADR-004: The ledger's wear estimator is independent of the simulator's truth

**Status:** accepted (Day 2)

## Context
We validate the ledger against the simulator's hidden ageing model (`sim/aging_truth.py`).
If the ledger reused that model or its parameters, a perfect score would prove nothing:
we would be grading the model against itself. A real fleet never has the true model
either. It has a model fitted on lab cells, applied to packs that behave a bit differently.

## Decision
`src/bg/ledger/estimator.py` is a separate semi-empirical model:

- **No shared code or parameters.** It never imports `bg.sim` (a test enforces this) and
  reads only `ledger.*` in `params.yaml`, never `aging.*`.
- **Simpler forms.** Temperature enters as `exp(a (T - 25))` instead of Arrhenius. The
  depth-of-discharge factor is averaged over the interval's two end samples. C-rate and
  Ah come from the SoC change between samples (5 min apart in fast-forward), not from the
  current every 30 s.
- **Perturbed values, 15–25 % off the truth:** calendar k −15 %, calendar temperature slope
  −15 %, SoC factor at 0 % +25 %, cycle k +20 %, cycle temperature slope −16 %, C-rate slope
  −17 %, deep-discharge factor +20 %.
- **Its own guess of pack history.** For the √t calendar law, the estimator assumes past
  conditions of 28 °C and 65 % SoC. The simulator assumes 30 °C and 60 %; the estimator
  doesn't know that.
- **Observable inputs only:** telemetry (SoC, pack temperature, state, station, vehicle
  odometer, BMS SoH), the swap log, driver segment, commissioning date, public weather.
  It never reads the simulator's per-driver behaviour (`drivers.swap_threshold_soc`,
  `drivers.load_factor`) or per-shop heat (`stations.shelf_temp_offset_c`), even though
  the seed script writes those columns. A test greps the ledger code for them.

## One form change made after looking at results (disclosed)
The first calendar term was the time-derivative of `k √t` at the pack's age:
`dQ = k dt / (2 √age)`. On a 1-day, 2,000-pack smoke run (seed 7, not a reporting seed)
it read **0.63× the truth in total and 0.38× on the shelf** (r = 0.96). The cause is a
modelling error, not a parameter: under the √t law, fade accrues in *equivalent time*.
A pack sitting hotter and fuller than its history ages at `k² / (2 Q)`, not `k / (2 √t)`.
We switched to the stateless equivalent-time form `dQ = k² dt / (2 k_hist √age)`, where
`k_hist` is the estimator's own guess of past conditions. On the same smoke run this gave
0.91× in total, with r = 0.994. No parameter values were changed. Results are reported on
a seed (1042) that was never used during development.

## Consequences
- Expect estimates to be biased by tens of percent while still ranking packs well. That
  is what we measure and report (`docs/progress.md`, Day 2).
- Money and "days of life" inherit the bias. They should be read as estimates with that
  error bar, until the estimator is calibrated on field SoH data.
- In production the same separation holds. The estimator is refitted on observed BMS SoH
  drift (Day 3+ item), never tuned on a hidden truth.

## Day 3 update: truth replaced by Schimpe et al. 2018

The truth model is now the full Schimpe et al. 2018 model (`aging_truth.py`, verified
against the paper). The estimator was re-derived against it, keeping the same rules:
simpler forms, values off by 15–25 %.

| estimator | truth (Schimpe 2018) | estimator value | offset |
|---|---|---|---|
| calendar k at 25 °C, 100 % SoC | Eq. 9 → 0.339 %/√day | 0.28 | −17 % |
| calendar temperature, exp(a(T−25)) | Arrhenius, Ea 20,592 → 0.027 /°C at 25–35 °C | 0.032 | +19 % |
| calendar SoC, linear f0 → 1 | Tafel term on the anode potential (Eq. 9, A1–A2); best linear fit f0 = 0.173 | 0.21 | +21 % |
| cycle k per FEC, 25 °C, 0.5C, 1-year-old pack | Eqs. 15 + 18 per cell → 0.00166 % | 0.002 | +20 % |
| cycle temperature, exp(b(T−25)) | effective 0.025 /°C at 30–40 °C | 0.021 | −17 % |
| C-rate slope | charge-current term (Eq. 17) effective 0.73 per 1/h at 35 °C; no discharge-rate term | 0.6, applied to charge and discharge | −18 % |
| depth of discharge | not a driver (paper, "Cycle aging model") | off (`cyc_dod_enabled: false`) | — |
| low-temperature terms (Eqs. 16–21) | included | not modelled | form |

**Two form changes, both disclosed.** Both were made on the 2k / 3-day smoke run
(seed 7), before the dev seed (42) or the report seed (1042) were run:

1. **Calendar: equivalent time → real time.** The Day 2 equivalent-time form
   (`k² dt / (2 k_hist √age)`) made sense against the Day 2 truth. The paper's Eq. 24
   instead integrates in real time, `k dt / (2 √τ)`. Against that, the old form read 1.34×
   too high overall (about 1.5× on a hot, full shelf), because it amplifies "hotter or
   fuller than history" a second time. The estimator now uses the published real-time
   form, `dQ = k(T, SoC) · dt / (2 √age)`, which is also simpler: the history guesses
   `hist_temp_c` and `hist_soc_pct` are gone. On the smoke run est/truth went from 1.34
   to 0.92, and r from 0.994 to 0.9997.
2. **Cycle: a √(365 d / age) factor.** The truth's cycle terms are √(Ah throughput), so a
   young pack wears faster per cycle. The estimator does not see throughput history; it
   assumes throughput grows in proportion to age.
