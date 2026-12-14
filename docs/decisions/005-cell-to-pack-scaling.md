# ADR-005: Cell-to-pack scaling for the ageing model

**Status:** accepted (Day 3)

## Context
The truth model (Schimpe et al. 2018, `aging_truth.py`) was fitted on single Sony
US26650FTC1 cells (LFP/graphite, C0 = 3 Ah). All its Ah and A terms are per cell:
throughput Q_Tot and Q_Ch in Ah, charge current I_Ch in A, with I_Ch,Ref = 3 A and C0 = 3 Ah
in the current factor exp(β (I_Ch − I_Ch,Ref)/C0). Our simulator works with a 51.2 V,
~50 Ah pack. Battery Smart's pack design (cell format, series/parallel layout) is unknown.

## Decision
- `pack.cells_parallel = 17` and `pack.cells_series = 16` in `params.yaml`, labelled
  `assumption — Battery Smart pack design unknown`. 17P × 3 Ah ≈ the 50 Ah pack; 16S ×
  3.2 V = 51.2 V. (The pack voltage now reads `pack.cells_series`; `battery.series_cells`
  is gone so there is one source.)
- Before the model sees them, pack current and pack Ah throughput are divided by
  `cells_parallel`. The model is then evaluated for one "average" cell, and its output, a
  fraction of capacity lost, is taken as the pack's fraction lost.
- C-rate is relative to C0 = 3 Ah per cell. At 17P a 0.5C pack charge (25 A) is 1.47 A per
  cell, i.e. 0.49C for the cell.
- The ageing clock τ (pack age in hours) and per-cell throughput φ_Tot, φ_Ch are per-pack
  state in the truth, which is what the rate-based form of Eq. 24 integrates over.

## Consequences
- Every cell is assumed identical, at the same temperature and current share. Real packs
  have cell-to-cell spread and thermal gradients, so the weakest cell, which limits the
  pack, ages faster than this average cell. The model therefore *understates* pack
  fade somewhat. The paper itself names thermal pack gradients as future work.
- If Battery Smart's packs use different cells (e.g. 18650 or prismatic, or NMC
  chemistry), `cells_parallel` and the whole `aging` block must be re-parameterised. The
  README states this caveat.
- The estimator (`ledger.estimator`) works in pack units (FEC, C-rate of the pack), so it
  does not depend on this choice. Only the truth does.
