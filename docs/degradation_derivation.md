# Degradation model: how the full-vs-20 % storage ratio is derived

Source: **Schimpe et al. 2018**, J. Electrochem. Soc. 165(2) A181–A193 (LFP/graphite,
Sony US26650FTC1, 3 Ah; PDF in `docs/papers/`). Code: `src/bg/sim/aging_truth.py`.
Values: `config/params.yaml` → `aging.*`. All Ah and A terms are **per cell**. The pack is
16S × 17P (assumption, ADR 005), so pack current ÷ 17 before the model sees it. Output is
the fraction of capacity lost, × 100 = SoH percentage points, applied to the whole pack.

## 1. Calendar ageing rate (Eq. 9)

$$
k_\text{Cal}(T,\text{SOC}) = k_\text{Cal,Ref}\;
\exp\!\Big[-\tfrac{E_{a,\text{Cal}}}{R_g}\Big(\tfrac{1}{T}-\tfrac{1}{T_\text{Ref}}\Big)\Big]
\Big[\exp\!\Big(\tfrac{\alpha F}{R_g T_\text{Ref}}\big(U_{a,\text{Ref}}-U_a(\text{SOC})\big)\Big)+k_0\Big]
\qquad [1/\sqrt{\text{h}}]
$$

| symbol | value | unit | paper ref |
|---|---|---|---|
| k_Cal,Ref | 3.694 × 10⁻⁴ | 1/√h (25 °C, SOC 50 %) | Table IV |
| E_a,Cal | 20,592 | J/mol | Table IV |
| α | 0.384 | – | Table IV |
| k₀ | 0.142 | – | Table IV |
| U_a,Ref | 0.123 | V (= U_a at SOC 50 %) | Table IV |
| T_Ref | 298.15 | K | Table IV |
| R_g, F | 8.314 J/(mol K), 96,485 C/mol | | |
| αF/(R_g T_Ref) | **14.947** | 1/V | derived |

k₀ is placed **outside** the exponential (the PDF layout is ambiguous; inside, exp(k₀) would
be a constant factor that cannot be told apart from k_Cal,Ref, so it could not have been fitted).

## 2. Anode potential U_a(SOC) (Eqs. A1–A2, Table AI)

Graphite lithiation is linear in SOC: x_a = 0.0085 + (SOC/100)(0.78 − 0.0085).

$$
\begin{aligned}
U_a(x) = {} & 0.6379 + 0.5416\,e^{-305.5309x} + 0.044\tanh\!\Big(-\tfrac{x-0.1958}{0.1088}\Big)
 - 0.1978\tanh\!\Big(\tfrac{x-1.0571}{0.0854}\Big) \\
& - 0.6875\tanh\!\Big(\tfrac{x+0.0117}{0.0529}\Big) - 0.0175\tanh\!\Big(\tfrac{x-0.5692}{0.0875}\Big)
\end{aligned}
$$

Values used (computed by the code, 25 °C):

| SOC | x_a | U_a (V) | Tafel term exp(14.947 (0.123 − U_a)) | + k₀ | k_Cal (1/√h) |
|---|---|---|---|---|---|
| 0 % | 0.0085 | 0.6844 | 0.0002 | 0.1422 | 5.25 × 10⁻⁵ |
| **20 %** | 0.1628 | **0.1805** | 0.4233 | **0.5653** | 2.088 × 10⁻⁴ |
| 25 % | 0.2014 | 0.1639 | 0.5428 | 0.6848 | 2.530 × 10⁻⁴ |
| 30 % | 0.2400 | 0.1488 | 0.6795 | 0.8215 | 3.035 × 10⁻⁴ |
| 50 % | 0.3943 | 0.1233 | 0.9955 | 1.1375 | 4.202 × 10⁻⁴ |
| 70 % | 0.5485 | 0.1084 | 1.2441 | 1.3861 | 5.120 × 10⁻⁴ |
| 90 % | 0.7029 | 0.0882 | 1.6827 | 1.8247 | 6.740 × 10⁻⁴ |
| 98 % | 0.7646 | 0.0867 | 1.7209 | 1.8629 | 6.882 × 10⁻⁴ |
| **100 %** | 0.7800 | **0.0864** | 1.7286 | **1.8706** | 6.910 × 10⁻⁴ |

## 3. The full-vs-20 % ratio

At equal temperature the Arrhenius factor and k_Cal,Ref cancel:

$$
\frac{k_\text{Cal}(100\%)}{k_\text{Cal}(20\%)} = \frac{e^{14.947(0.123-0.0864)}+0.142}{e^{14.947(0.123-0.1805)}+0.142}
= \frac{1.7286+0.142}{0.4233+0.142} = \frac{1.8706}{0.5653} = \mathbf{3.31}
$$

Same at any temperature (3.31 at 25 °C and 40 °C). 98 %/20 % = 3.30; 98 %/30 % = 2.27.
Note the k₀ offset caps the ratio: without it, the Tafel ratio alone would be 4.08.

Temperature (same SOC): 30 °C 1.15×, 35 °C 1.31×, 40 °C 1.49×, 45 °C 1.69× vs 25 °C.

## 4. How intermittent storage is integrated

The paper's calendar law is Q_loss = k_Cal(T,SOC) √τ, with τ the calendar time in hours.
Conditions change every tick (30 s), so the law has to be integrated over a changing k.

**What the simulator's truth does: the rate-based form (paper Eq. 24), on one shared clock.**
Each pack carries its calendar age τ (initial age drawn uniform 0–730 days). Every tick:

$$
\Delta Q_\text{cal} = k_\text{Cal}(T_t,\text{SOC}_t)\,\big(\sqrt{\tau+\Delta t}-\sqrt{\tau}\big) \approx k_\text{Cal}(T_t,\text{SOC}_t)\,\frac{\Delta t}{2\sqrt{\tau}}
$$

τ advances by Δt whatever the SOC. So an hour at 100 % costs exactly 3.31× an hour at 20 %
for the same pack on the same day, and the cost of an hour falls as 1/√age.

Example: a 1-year-old pack (τ = 8,760 h), 10 h at 30 °C → 0.00423 SoH points at 100 %,
0.00128 at 20 %, 0.00155 at 25 %.

**Equivalent-time method (not used in the truth).** The alternative carries the accumulated
loss Q and, when conditions change, finds the time t_eq = (Q/k_new)² at which the new
condition would have produced Q, then advances t_eq by Δt:

$$
\Delta Q = k_\text{new}\big(\sqrt{t_\text{eq}+\Delta t}-\sqrt{t_\text{eq}}\big) \approx \frac{k_\text{new}^2\,\Delta t}{2Q}
$$

Under this method the marginal cost of storage scales with k², so 100 % vs 20 % would be
3.31² ≈ **11×** per hour for the same history, not 3.31×. The rate form is the paper's own
integration rule and the more conservative of the two for our claim, so we keep it. History:
the ledger's *estimator* used the equivalent-time form for a while (ADR 004) and was moved
back to the rate form (progress.md, Day 3). The truth uses the rate form (code above).

## 5. Cycle terms (for completeness, Eqs. 15, 18, 21)

$$
\Delta Q_\text{cyc} = k_\text{HighT}\,\Delta\sqrt{\phi_\text{Tot}} + k_\text{LowT}\,\Delta\sqrt{\phi_\text{Ch}} + k_\text{LowT,HighSOC}\,\Delta\phi_\text{Ch}
$$

φ_Tot = |Ah| throughput, φ_Ch = charge Ah, per cell. k_HighT,Ref = 1.456 × 10⁻⁴ 1/√Ah,
E_a = 32,699 J/mol. k_LowT,Ref = 4.009 × 10⁻⁴ 1/√Ah, E_a = 55,546 J/mol (grows when colder),
β = 2.64 h. k_LowT,HighSOC,Ref = 2.031 × 10⁻⁶ 1/Ah, E_a = 233,000 J/mol, β = 7.84 h, active
only above SOC 82 %. I_Ch,Ref = 3 A, C₀ = 3 Ah. In Delhi's temperatures the low-temperature
terms are near zero.

## 6. Wear breakdown in the baseline

Today's shops (baseline policy), current fleet (5,000 packs, 1,001 drivers, 30 shops),
14 days, seeds 43–47, mean per run. Units: SoH points summed over all packs. Calendar wear is
split by the pack's charge at each 30 s tick.

| wear | SoH points | share |
|---|---|---|
| **Calendar, charge ≥ 90 %** | **454.7** | **69.4 %** |
| of which ≥ 98 % | 424.0 | 64.7 % |
| of which 90–98 % | 30.7 | 4.7 % |
| Calendar, charge < 90 % | 157.6 | 24.1 % |
| of which 50–90 % | 117.6 | 18.0 % |
| of which < 50 % | 40.1 | 6.1 % |
| Cycling (all three cycle terms) | 42.5 | 6.5 % |
| **Total** | **654.8** | 100 % |

Calendar wear by location: shelf 418.6, road 173.9, charger 19.8.
So about 70 % of today's wear is calendar ageing at high charge, nearly all of it at ≥ 98 %.
That is the part a charging schedule can move; cycling (6.5 %) it cannot.
Source: probe runs `data/sim_v2/packs_sweep/runs/r0_rest10_baseline_*` (frozen HEAD 57160a3), see
`docs/packs_and_sensitivity.md`.

## Caveats
- One LFP cell from one paper. Battery Smart's chemistry and cell are unconfirmed.
- The ratio comes from the anode potential, which is a chemistry property; the absolute rate
  (k_Cal,Ref) is cell-specific. The 3.31× is more transferable than the SoH points.
