# Degradation model: independent validation of the storage-charge effect (Session 9, Part 1.7)

**Status: plan written, comparison NOT run.** Network access is off in this session, so the
three datasets could not be downloaded. The user must download the files below into
`data/validation/<dataset>/` (gitignored); the comparison then runs as described. Until it
runs, the storage-charge effect rests on one study (Schimpe et al. 2018) and is labelled
"model, not independently validated" in `docs/readiness.md`.

## What is being tested

Guardian's saving comes from the calendar-ageing rate's dependence on storage charge. Our
model (Schimpe 2018, `src/bg/sim/aging_truth.py`, derivation in
`docs/degradation_derivation.md`) separates temperature and charge:
k_Cal(T, SOC) = Arrhenius(T) × g(SOC). So it predicts **the same charge ratio at every
temperature**. Both the ratio and the temperature independence are tested.

Model predictions, k_Cal(SOC) / k_Cal(50 %), identical at 25, 40, 45 and 60 °C (computed
with `calendar_rate`, params as committed):

| SOC | 0 % | 12.5 % | 25 % | 30 % | 37.5 % | 50 % | 62.5 % | 75 % | 80 % | 87.5 % | 100 % |
|---|---|---|---|---|---|---|---|---|---|---|---|
| ratio vs 50 % | 0.125 | 0.356 | 0.602 | 0.722 | 0.878 | 1.000 | 1.085 | 1.351 | 1.476 | 1.585 | 1.645 |

The ratios that matter for the claim: 100 % / 25 % = **2.73**, 100 % / 30 % = **2.28**,
100 % / 20 % = **3.31** (Schimpe's anode-potential term; see the derivation).

## Datasets (none were used to build the model)

| # | dataset | cells | storage conditions | where |
|---|---|---|---|---|
| 1 | Naumann et al. 2020, LFP calendar ageing | Sony/Murata US26650FTC1 LFP (same family as Schimpe, different study and lab protocol) | 17 conditions: SOC and temperature grid | Mendeley Data, DOI 10.17632/kxh42bfgtj.1 |
| 2 | Stanford decade-long calendar ageing | K2 LFP18650 | 50 % and 100 % SOC, several temperatures | github.com/viveklam/Joule-Decade-Calendar-Aging |
| 3 | 228 Ah prismatic LFP calendar dataset | 228 Ah prismatic LFP (closest to EV packs) | 30 / 50 / 80 / 100 % SOC at 25 / 45 / 60 °C | Mendeley Data, DOI 10.17632/dhr726bk6z.1 |

Files to download (user): the full archive of each record above, unchanged. Record the
download date and file hashes in `data/validation/README.txt`.

## Comparison method (fixed before any data is seen)

1. **Measured fade per condition.** From each check-up series, take capacity relative to
   the first check-up, Q_loss(t) = 1 − C(t)/C(0). Fit Q_loss = k √t by least squares
   through the origin, per cell; average k over replicate cells of a condition. Report the
   fit R² and, as a check that does not assume √t, the fade at the latest time all
   conditions of that temperature share (linear interpolation between check-ups).
2. **Measured ratio** at matched temperature: k(SOC) / k(50 %). Dataset 1: every SOC at its
   temperatures; dataset 2: 100 % / 50 % at each temperature; dataset 3: 30, 80, 100 % vs
   50 % at 25, 45 and 60 °C. Where 50 % is missing at a temperature, use the nearest SOC
   present and say so.
3. **Error** per condition: e = ln(predicted ratio / measured ratio). Report e, the mean |e|
   per dataset and the worst condition. Uncertainty: bootstrap over replicate cells
   (1,000 draws) for a 90 % interval on the measured ratio.
4. **Temperature independence:** for datasets 2 and 3, report whether the measured 100 %/50 %
   ratio changes with temperature by more than its 90 % interval.
5. **Claim-relevant ratio:** the high-vs-low storage ratio closest to our 100 % / 20-30 %
   (dataset 3: 100 % / 30 %; dataset 1: 100 % / 25 % or nearest), measured vs predicted.

**Pass rule (set now):** the storage-charge effect counts as independently validated if, on
at least two of the three datasets, the claim-relevant ratio is within ±25 % of the
prediction (|e| ≤ 0.22) and the measured ratio is above 1.5. If the measured ratio is lower
than predicted, every wear claim is rescaled: the avoidable wear scales with
(measured ratio − 1)/(predicted ratio − 1), and that factor is written into
`docs/claims.md` next to each claim. If it is higher, claims are NOT scaled up.

## Script (to write when the data is present)

`scripts/validate_degradation.py <dataset_dir>`: reads the check-up tables, does steps 1-5
and writes the tables into this file under "Results". It must not import anything from
`config/params.yaml` other than the aging parameters, and never refits them.

## Results

Not run (no network in Session 9). Owner: user downloads the three archives.

## To do: low-temperature (plating) term (added Session 10 side work, brain rule B5)

The pass rules above are unchanged. This is a separate open item.

The simulator's truth and brain rule B5 (cold guard) both use the Schimpe 2018 low-temperature
cycle term (`aging.cycle_low_t.*`). Any B5 gain in the simulator is the model agreeing with
itself. Before B5 can be claimed, check the term against published LFP cycle-ageing data at
about 0-10 degC with more than one charge rate. Nothing downloaded, no values taken yet.
Candidates (coverage of 0-10 degC and of several charge rates still to be confirmed for each):

- Schimpe et al. 2018, JES 165 A181, doi:10.1149/2.1181714jes: the source of the constants.
  Not independent; listed only to read which temperatures and C-rates the fit covered.
- Preger et al. 2020, JES 167 120532, doi:10.1149/1945-7111/abae37 (Sandia LFP/NCA/NMC 18650
  cycling, data on https://www.batteryarchive.org): check whether any LFP cells were cycled
  below 15 degC.
- Waldmann et al. 2014, J. Power Sources 262, 129, doi:10.1016/j.jpowsour.2014.03.112
  (ageing from -20 to 70 degC): check the cell chemistry; if not LFP, use only as a
  qualitative check of the plating onset.
- A dataset of LFP cells charged at 0-10 degC at two or more C-rates, with capacity
  check-ups: none known yet; ask mentors (an OEM or swap operator may hold winter field data).
