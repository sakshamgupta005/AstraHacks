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

## 4. Measured in simulation: opening hours and the scheduler

Proof runs: 20k packs, 14 days, planted bad actors, same world and seed for both policies.
Development seed 42, reported seed 1042 (never looked at before the code was frozen).
Wear is the simulator's **truth** (Schimpe model), in SoH points summed over all packs.
Stations open 08:00–22:00.

| seed 1042 | baseline | scheduler | change |
|---|---|---|---|
| all wear | 4,112 | 3,202 | **−22.1 %** |
| shelf wear | 2,286 | 1,429 | −37.5 % |
| … of which overnight (22:00–08:00) | 952 (**41.7 %** of shelf) | 467 | **−50.9 %** |
| … overnight, sitting at ≥ 98 % SoC | 937 | 292 | **−68.9 %** |
| partial swaps | 4,899 | 2,901 | −41 % |
| stranded drivers | 0 | 0 | |
| swaps | 241,698 | 241,032 | −0.3 % |

Dev seed 42 gives the same picture: all wear −22.0 %; overnight shelf 946 → 465 (−50.9 %);
overnight at full 931 → 290 (−68.9 %); partial swaps 2,804 → 1,078.

The ledger (which never sees the truth) values the fleet's wear at ₹85.5 lakh under the
baseline and ₹69.1 lakh under the scheduler over the 14 days, for 20k packs. Policy-caused
wear (FULL_DWELL) drops from ₹19.6 lakh to ₹8.4 lakh.

**What makes it work:** the overnight plan alone barely helps. Most packs that sit full
all night became full in the afternoon or evening, because a station holds more packs
than it hands out before closing. The scheduler therefore charges just in time all day,
for yesterday's swaps in the next 4 h + 50 %. Overnight it charges only what the morning
needs, backwards from opening.

**Caveats:** the demand forecast is "same hours yesterday". There is no live SoC/location
forecast yet. The pack price (₹45,000) is a placeholder. All of this is the model, not
field data.

## 5. Driver coins are NOT a battery-savings lever

In the Schimpe model, drivers cause **~0.4 % of all pack wear** (seed 1042: 0.38 %, OVERLOAD
only; depth of discharge is not an ageing driver). Even perfect driving could save at
most that. At 0.02 coins/km, coins cost **6.6×** all driver-caused wear (₹2.14 lakh vs ₹0.33
lakh over 14 days for 20k packs).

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

## Inputs for the company view (machine-readable)

`GET /v1/company/savings` reads this block. Update it when a headline run replaces these
numbers. All of it is the simulation model, not field data.

```yaml
model_packs: 20000            # packs in the run these numbers come from
model_days: 14
ledger_rupees_baseline: 8550000   # ledger value of all wear, baseline (Day 3 headline, seed 1042)
ledger_rupees_scheduler: 6910000  # same, with the just-in-time scheduler
truth_wear_reduction: 0.221       # truth (simulator) all-wear reduction, same runs
fleet_packs: 270000           # Battery Smart fleet size (brief); scaling is linear, an assumption
pack_cost_rupees: 45000       # placeholder (params: ledger.money.pack_cost_rupees)
source: "Day 3 headline runs (20k x 14 d, seed 1042); not yet refreshed from the Day 3 finish chain"
```
