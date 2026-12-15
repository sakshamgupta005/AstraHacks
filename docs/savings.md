# Where the savings come from

All numbers below come from the ageing model of **Schimpe et al. 2018** (J. Electrochem.
Soc. 165 A181, LFP/graphite; `src/bg/sim/aging_truth.py`, values in `config/params.yaml`).
Like the simulation, they assume LFP cells; Battery Smart's chemistry is unconfirmed.

## 1. State of charge on the shelf is the main lever

Calendar ageing rate (Eq. 9, with the anode potential Ua(SOC) from Eqs. A1–A2):

| shelf SoC | Ua (V) | k_Cal(100 %) / k_Cal(SoC) |
|---|---|---|
| 20 % | 0.181 | **3.31×** |
| 25 % | 0.164 | **2.73×** |
| 30 % | 0.149 | **2.28×** |
| 50 % | 0.123 | 1.64× |
| 80 % | — | 1.11× |
| 90 % | — | 1.03× |

The ratio is **the same at 25 °C and at 40 °C**: in Eq. 9 the temperature factor and the SoC
factor multiply, so it cancels. A pack that waits at its returned 20–30 % SoC instead of at
100 % ages **2.3–3.3× slower** on the calendar, at any temperature. The just-in-time story
rests on this.

Example: a 1-year-old pack waiting 10 hours overnight at 30 °C loses 0.0042 SoH points
at 100 % SoC against 0.0015 at 25 % SoC.

## 2. Temperature

Calendar ageing at equal SoC (Arrhenius, Ea = 20,592 J/mol):

| | 30 °C | 35 °C | 40 °C | 45 °C |
|---|---|---|---|---|
| k_Cal(T) / k_Cal(25 °C) | 1.15× | 1.31× | 1.49× | **1.69×** |

So 20 °C hotter is ~1.7×. **Do not use "doubles every 10 °C"**: for this cell it is ~1.3×
per 10 °C. Cycle ageing at high temperature (Ea = 32,699 J/mol) is a bit steeper: ~1.5×
per 10 °C at 25–35 °C.

The low-temperature terms (lithium plating, Eqs. 16–21) grow when it is colder and with
charge current. At Delhi temperatures they are small (at 35 °C and 0.5C charging, for a
1-year-old pack, the low-temperature term adds ~1/6 of the high-temperature one per cycle; the high-SoC term ~3e-4
of it). We keep them for winter mornings.

## 3. Depth of discharge is not a lever (for this model)

The paper found no correlation of cycle ageing with cycle depth. Harm from deep cycles
appears only through time and charging at high SoC. So the ledger has no driver
"deep discharge" blame by default (`ledger.estimator.cyc_dod_enabled: false`).

## 4. Measured in simulation: the scheduler (Day 3 finish headline runs)

Headline runs: 20k packs, 14 days, 30 s ticks, planted bad actors, reported seed 1042
(never used for tuning). 12 of 119 stations (10 %, an assumption) are open 24 h; the rest
open 08:00–22:00. Wear is the simulator's **truth** (Schimpe model), in SoH points summed
over all packs. Advisory 60 % = staff follow the scheduler for 60 % of packs and plug the
rest in at once.

| seed 1042 | May baseline | May automatic | May advisory 60 % | Dec baseline | Dec automatic | Dec advisory 60 % |
|---|---|---|---|---|---|---|
| all wear (truth) | 4,129.9 | 2,881.9 | 3,015.7 | 2,725.4 | 1,923.8 | 2,005.9 |
| **wear cut vs baseline** | | **30.2 %** | **27.0 %** | | **29.4 %** | **26.4 %** |
| overnight wear at full | 931.6 | 264.8 (−71.6 %) | 348.0 (−62.6 %) | 591.7 | 167.1 (−71.8 %) | 219.9 (−62.8 %) |
| ledger value of all wear (₹20,000/pack) | ₹38.1 lakh | ₹28.7 lakh | ₹29.7 lakh | ₹24.0 lakh | ₹18.2 lakh | ₹18.8 lakh |
| stranded drivers | 513 | 425 | 442 | 513 | 425 | 442 |
| blocked by closure | 0 | 0 | 0 | 0 | 0 | 0 |
| partial swaps | 7,781 | 6,682 | 6,880 | 7,781 | 6,682 | 6,880 |
| swaps | 246,784 | 246,178 | 246,301 | 246,784 | 246,178 | 246,301 |

May and December have identical swap, stranded and partial counts: in this model the
season changes temperature (so wear), not driving. December wears less in total (cooler),
and the cut is almost the same.

**Stranding is a hard rule and holds:** the scheduler never strands more drivers than
today's charging, in every headline run and every sweep row (`docs/figures/sensitivity.json`).

**Limitation, not a finding about Battery Smart:** the simulated baseline strands 513
drivers in 14 days at 20k packs. That is a stock artifact of the simulator (too few packs
per driver in this world), not something we know about the real network. With more stock
and the same demand (5k × 7 d, seed 1042, 1,852 drivers, 30 stations, packs 5,000 → 7,000)
the baseline strands 0 and the scheduler's wear cut is **35.3 %** (6,000 packs: 6 stranded,
32.2 %; 8,000: 0 stranded, 37.4 %).

**Forecast (scheduler runs, 1 h windows per station):** P50 MAE 2.04 swaps vs 2.46 for
"same hour yesterday" (−16.9 %); P90 coverage 0.887 (target 0.90). At 4 h: MAE 3.44 vs
4.05 (−14.9 %), coverage 0.909. The live signal adds nothing over the habit at 4 h (habit-only
MAE 3.43).

**Sensitivity** (5k packs × 7 days, seed 1042, May, no ledger: a smaller world than the
headline, so its reference cut is 26.4 %, not 30.2 %). `docs/figures/sensitivity.png`:

| knob | cases → wear cut |
|---|---|
| stock (packs on the shelf per daily swap) | 1.00 → 32.5 %; 0.72 → 26.4 %; 0.48 → **17.4 %** |
| hours | all 08–22 → 31.4 %; 10 % 24 h → 26.4 %; all 24 h → 27.7 % |
| spare packs | 0 → 27.8 %; 1 → 27.3 %; 2 → 26.4 %; 4 → 25.9 % |
| forecast noise | 0 → 26.4 %; ±30 % → 25.6 %; ±50 % → 25.1 % |
| compliance | 30 % → 19.0 %; 60 % → 23.5 %; 90 % → 26.0 %; 100 % → 26.4 % |

Partial swaps rise under the scheduler in several sweep rows (e.g. 336 → 387 at ±30 %
noise, 336 → 416 at 30 % compliance), but never stranding.

**Caveats:** all of this is the model, not field data. The 10 % share of 24 h stations is
an assumption. Wear is truth; the ledger (which never sees the truth) values it at
₹20,000 per pack, an assumption (`ledger.money.pack_cost_rupees`).

## 5. Driver coins are NOT a battery-savings lever

In the Schimpe model, drivers cause **~0.4 % of all pack wear** (seed 1042: 0.38 %, OVERLOAD
only; depth of discharge is not an ageing driver). Even perfect driving could save at
most that. At 0.02 coins/km, coins cost **14.8×** all driver-caused wear (₹2.15 lakh vs ₹0.15
lakh over 14 days for 20k packs, at ₹20,000 per pack).

**Never pitch coins as saving batteries.** Driver attribution and the fair referee stay
as analytics (who overloads, who is unfairly judged).

Coins get a new purpose on Day 4: a **loyalty loop**, like a UPI app's reward coins.
Coins are spent as discounts at partner shops (shop-funded, so they cost Battery Smart
almost nothing). They are earned for behaviour that helps the *scheduler*:
- telling the app "I'll swap at station X in ~30 min" (an intent signal that improves the
  forecast; the forecast already accepts `driver_intent`, see `bg/forecast`);
- swapping off-peak (flattens demand);
- gentle driving (a small badge, not a savings claim).

The existing coin code stays until Day 4 replaces it.

## 6. Savings calculator (fleet, per year)

**Formula:** savings per year = pack replacement spend per year × wear reduction.

| input | value | status |
|---|---|---|
| fleet size | 270,000 packs | from the brief |
| replacement cost per pack | ₹20,000 | **assumption**: ~2 kWh × ₹9–10.5k/kWh (EAI 2W/3W estimate); the same parameter (`ledger.money.pack_cost_rupees`) drives the ledger, scores and company view |
| pack life | 3–4 years | **assumption** |
| replacement spend per year | 270,000 × ₹20,000 ÷ 4 = **₹135 crore** to ÷ 3 = **₹180 crore** | derived |
| wear reduction → spend reduction | 1 : 1 | **assumption**: a pack is replaced at a fixed SoH threshold, so life grows as wear slows; spend falls by the same fraction as wear |
| wear reduction | from the runs above | **simulation**, not field data |

| case | wear reduction | spend / yr | **savings / yr** |
|---|---|---|---|
| **high**: automatic, best season (May), 3-year life | 30.2 % (measured, 20k × 14 d) | ₹180 crore | **₹54.4 crore** |
| automatic, December, 3.5-year life | 29.4 % (measured) | ₹154 crore | ₹45.4 crore |
| advisory 60 %, worst season (Dec), 4-year life | 26.4 % (measured) | ₹135 crore | ₹35.6 crore |
| **low**: advisory 60 %, Dec, low stock, 4-year life | **15.6 %** (estimate: 17.4 % low-stock sweep × 26.4/29.4 advisory ratio; **not a single measured run**) | ₹135 crore | **₹21.1 crore** |

**Range: about ₹21–54 crore per year.** Scaling a 20k-pack simulation linearly to 270k
packs is an assumption. Nothing here is field data.

## Inputs for the company view (machine-readable)

`GET /v1/company/savings` reads this block. Update it when a headline run replaces these
numbers. All of it is the simulation model, not field data.

```yaml
model_packs: 20000            # packs in the run these numbers come from
model_days: 14
ledger_fade_pct_baseline: 3811.63   # ledger estimate of all wear, SoH points summed over packs (Day 3 finish headline, May, seed 1042)
ledger_fade_pct_scheduler: 2866.28  # same, with the just-in-time scheduler (automatic)
truth_wear_reduction: 0.302       # truth (simulator) all-wear reduction, same runs
fleet_packs: 270000           # Battery Smart fleet size (brief); scaling is linear, an assumption
# rupees = fade / (100 - eol_soh_pct) x ledger.money.pack_cost_rupees (config/params.yaml)
source: "Day 3 finish headline runs (20k x 14 d, May, seed 1042, 30 s ticks, 10 % 24 h stations)"
```
