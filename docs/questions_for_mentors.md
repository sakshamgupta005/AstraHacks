# Questions for mentors / Battery Smart

Each answer replaces an assumption in `config/params.yaml` or the simulator. The parameter
is named in brackets.

1. **Share of 24-hour stations.** What fraction of stations are open around the clock?
   We assume 10 %. [`stations.share_24h`]
2. **Pack chemistry.** LFP or NMC? The ageing model (Schimpe 2018) is for LFP/graphite. If
   the packs are NMC, the shelf-SoC lever changes size. [`aging.*`]
3. **Pack cost and life.** What does a pack cost, and after how many years or at what SoH
   is it replaced? We assume ₹20,000 (~2 kWh × ₹9–10.5k/kWh), replacement at 80 % SoH,
   and a 3–4 year life. [`ledger.money.pack_cost_rupees`, `ledger.money.eol_soh_pct`]
4. **Remote charger control.** Can chargers be started and stopped remotely, or does shop
   staff plug packs in by hand? This decides automatic vs advisory mode. [`scheduler.compliance`]
5. **Packs held per station vs daily swaps.** How many packs does a typical station hold,
   and how many swaps does it do per day? Simulated stranding depends heavily on this
   ratio. Our baseline strands drivers because stock is tight. [`sim.world.drivers_per_battery`]
6. **Opening hours.** What are typical opening hours, and do they differ by area or
   season? We assume 08:00–22:00. [`stations.open_hour_local`, `stations.close_hour_local`]

## 2W pack size (Session 7)
Simulation v2 uses 2.56 kWh for two-wheeler packs (same as 3W; assumption). Sweep, Delhi
5k x 7 d, seed 42, baseline: 1.5 kWh -> 2.2-2.5 visits/rider-day at ~20-21 % charge;
2.0 kWh -> 1.7-1.9 at ~24-25 %; 2.56 kWh -> 1.3-1.5 at ~27-28 %. What is the Battery Smart
2W pack size? (The "3-5 swaps a day" source is from another network, Baaz.)

## Stock between stations (Session 7)
Do you move packs between stations (by van or otherwise)? How is shelf stock per station
decided?

## Fleet packs per vehicle (2026-12-19)
How many packs does the network own per vehicle on the road, and how many of those sit
on shop shelves at any time? We model 2.7 packs per pack carried (Battery Smart's public
270k packs ÷ 100k drivers), which with 85 % e-rickshaws carrying two packs is 5.0 packs per
vehicle (3.15 on shelves). The saving depends on it: wear cut 5 % at 1.5 packs per carried
pack, 24 % at 2.0, 35 % at 2.7, 38 % at 3.0 (`docs/packs_and_sensitivity.md`). Do
e-rickshaws carry one pack or two? [`sim.world.drivers_per_battery`, `segments.share_erickshaw`]

## Session 10 (2026-12-20): what decides whether 2.7 packs per driver can work
- How many swaps does a typical e-rickshaw driver do per day?
- How many chargers does a typical station have, against how many packs on its shelf?
- At a busy station, what share of drivers today leave without a full pack, or wait more
  than 5 minutes?
- How long does a shop charger take to bring a returned pack (about 20 %) to full? (Session 10, Part 1b.3: the model assumes 0.5 C, about 1.7 h.)
