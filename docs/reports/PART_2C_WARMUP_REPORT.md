# Part 2c Report — v4 Warm-up Library, K Check, and Codex Branch Review

Date: 2026-12-26 | Branch: `main` | Base code commit: `3f0f7eb` (only `scripts/warmup_library.py` changed: 3-line `.meta.json` sidecar export; no `src/` changes)

## Plain-words summary
We built all 20 registered v4 warm-up snapshots (`14,000` and `17,500` packs × seeds `43–52`, 7 days, level 0, CRN) in **15.3 minutes** (`242 MB` total). Every snapshot restores, hands over to Guardian with 7 days of forecaster history (`fc.days = 7`), and steps cleanly. The **honest caveat** is that on a 7-day run alone, daily failed visits (`stranded + partial`) are still flagged **UNSETTLED** by Welch's rule at both pack counts — `wear` and `stock` are flat from day 2, so the snapshots are usable for **screening** (never `claims.md`), and `K` should be rechecked once 21-day v4 baselines exist.

No headline run was started (still `DRAFT`, unapproved). Nothing from `codex/*` was merged (read-only review completed below; findings must be resolved before merging).

## 1. Seed-rule reconciliation & headline approval
- **10 seeds (`43–52`):** warm-up library and snapshot screening only (ADR 025, `docs/progress.md`, S12 note 1). Screening never enters `docs/claims.md`.
- **30 seeds (`43–72`):** registered headline rerun and guardrail verdicts (Session 11 note 4, user decision: overrides note 3's "43–52"; driver-minutes upper 95% bound `≤ +0.5 min/driver-day` AND failed-visit upper 95% bound `≤ +0.15 pp`, joint power stated). `CLAUDE.md`, `AGENTS.md`, and ADR 025 still say `43–52` and are stale on this point.
- **Headline run approval:** **No** — still marked `DRAFT` in `docs/acceptance_log.md` (14,000 packs, seeds `43–72`, 6 arms = 180 full 21-day runs, ~8–10 h at 10 workers). Not started.

## 2. Warm-up library build (screening infrastructure, not a claim)
Registered in `docs/acceptance_log.md` (Session 12 note 2) before running. All numbers below are **screening infrastructure / development**.

- Command: `uv run python scripts/warmup_library.py --days 7 --batteries 14000 17500 --seeds 43 44 45 46 47 48 49 50 51 52 --jobs 10`
- Config: v4 (`config/calibration_v4.yaml`, note 7 defaults: `2.0 kWh` packs, `chargers_per_pack = 1.0`, published hours on arrival + 30 min wait), CRN on, stock by demand, `1,852` drivers, `44` stations, start `2027-02-01`, Guardian level 0 (`scheduler.zero_holdback=1`).
- Prior jobs check: no active sim/batch jobs running (only IDE/Jupyter Python processes); 12 logical CPUs; 88 GB free disk.
- Keep-awake note: inline `SetThreadExecutionState(0x80000001)` failed a signed-int cast in PowerShell 5.1; a separate keep-awake daemon immediately engaged `[uint32]'0x80000001'` and was stopped once the batch ended.

| packs | snapshots | `.meta.json` | wall s (min/med/max) | mean 7d wear | mean 7d failed (`stranded+partial`) | `chargers_total` |
|---|---|---|---|---|---|---|
| 14,000 (`N_min` note 7) | 10 / 10 | 10 / 10 | 353.6 / 365.0 / 377.0 | 940.81 | 283.9 | 10,596 |
| 17,500 (`1.25× N_min`) | 10 / 10 | 10 / 10 | 492.3 / 513.3 / 523.9 | 1,183.45 | 258.9 | 14,096 |

Total batch wall time: **917.3 s** (15m 18s). Total snapshot size: **242 MB** (11.44–13.03 MB each, git-ignored under `data/snapshots/`).

## 3. Warm-up length `K` check (`scripts/warmup_k.py` rule)
Pre-check on existing 7-day `data/sim_v2/s11/nmin7/b_14000_{43,44}` (2 seeds, 6 increments): Welch `K = 5` days, so `max(5, forecast.habit_days=7) = 7`.

10-seed check on the new warm-up `.meta.json` sidecars (seeds `43–52`, 6 daily increments; caveat: `LAST = 7` exceeds the 6 increments, so day 2 sits inside the trailing reference mean):

| packs | metric | raw daily mean (days 2–7) | 3-day smooth | 6-day mean | Welch status |
|---|---|---|---|---|---|
| 14,000 | `wear` | 134.67, 130.68, 131.20, 130.60, 133.61, 137.97 | 132.68, 132.18, 130.83, 131.80, 134.06, 135.79 | 132.89 | flat (`first=0`) |
| 14,000 | `stock` | 10,566.3 constant | 10,566.3 constant | 10,566.30 | flat (`first=0`) |
| 14,000 | `failed` | 18.3, 35.2, 41.2, 34.3, 35.8, 40.3 | 26.75, 31.57, 36.90, 37.10, 36.80, 38.05 | 34.53 | **UNSETTLED** (day 2 low pulls mean down; day 7 is 38.05 vs 37.98 upper +10%) |
| 17,500 | `wear` | 169.56, 164.38, 164.96, 164.20, 167.97, 173.33 | 166.97, 166.30, 164.51, 165.71, 168.50, 170.65 | 167.11 | flat (`first=0`) |
| 17,500 | `stock` | 14,066.3 constant | 14,066.3 constant | 14,066.30 | flat (`first=0`) |
| 17,500 | `failed` | 16.7, 33.8, 36.1, 35.1, 40.1, 40.8 | 25.25, 28.87, 35.00, 37.10, 38.67, 40.45 | 34.22 | **UNSETTLED** (mild upward climb days 6–7: 35.0 → 40.45) |

**Implication:** `K = 7` snapshots are ready for **screening** (all arms branch from the same warmed-up state with 7 days of forecaster history), but `K` must be rechecked on 21-day v4 baselines at `14,000` / `17,500` packs before claiming `failed` has reached steady state at day 7.

## 4. Snapshot readiness check
Verified on `v4_n14000_s43_k7.pkl` and `v4_n17500_s43_k7.pkl`:
- `restore`: OK (`world_version=v4`, `crn=True`, `chargers_per_pack=1.0`, `battery.nominal_kwh=2.0`, `zero_holdback=True`, `day=7.0`, `fc_type=FleetForecaster`, `fc.days=7` checked on 14k `s43`).
- `handover` (starting champion knobs + `nudges="learn"`): OK (`zero_holdback=False`, `eng=True`, `fc_same=True`).
- `w.step(30.0)`: OK (advances to `2027-02-08T00:00:30+00:00`).

## 5. Review of Codex branches (read-only, NOT merged)
Common merge base with `main` (`3f0f7eb`): `fcdf4aa`.
- `origin/codex/nudge-routing`: `7bca8ab`, `e62209f`, `71a7e2c`
- `origin/codex/redirect-calibration`: adds `ff44a12` on top of `71a7e2c`
- Conflicting files in `git merge-tree`: `docs/progress.md`, `docs/readiness.md`, `src/bg/learn/nudge.py`.

| item | classification | finding |
|---|---|---|
| `7bca8ab`: `src/bg/learn/nudge.py` `_minutes_per_km` | **bug** | `getattr(world, "traffic", None)` silently swallows `HiddenTruthError` (subclass of `AttributeError`) because `"traffic"` is not in `WORLD_VISIBLE` (`src/bg/sim/v2/guard.py`). Traffic-aware routing (`WorldV3.traffic`, public time-of-day CSV) is dead on `main` and masks wall errors. Fix: expose a read-only traffic factor on `WorldView` + update wall test instead of swallowing `AttributeError`. |
| `7bca8ab`: `src/bg/learn/nudge.py` `day_sw` | **bug** | `main` replaced `defaultdict(lambda: [0, 0])` with `defaultdict(_zero_pair)` so `bg.sim.snapshot` can pickle `NudgeEngine`. `7bca8ab` keeps the `lambda`; merge must preserve `_zero_pair`. |
| `7bca8ab` vs `main`: `src/bg/learn/nudge.py` v4 per-visit | **bug (merge conflict)** | `main` added `visit_done()` (per-visit resets of `la_today`, `bk_today`, `bt_today`, `offers_today`) and replaced `d in self.slots` with the ±2 h `self.slots.get(d)` guard. Merge must keep both `main`'s v4 logic and the new commitment tracking. |
| `7bca8ab`: `src/bg/learn/nudge.py` arrival hours | **open (minor)** | `world.open_h[s] <= arrival_h[s] < world.close_h[s]` handles non-wrapping hours (`is24` → `0..24`) but would break on overnight wraparound. (`world.open_mask()` IS safe on `main`: `WorldView` maps it to `w.scheduled_open_mask`.) |
| `7bca8ab`: `world._lookahead_ask(...)` | **not a bug** | Returns `bool` on `main` (`src/bg/sim/v2/world.py:305-315`), matching `7bca8ab`. |
| `e62209f` / `71a7e2c`: `src/bg/audit/`, `scripts/audit_station.py`, `docs/brain/codex_log.md` | **not a bug** | Conflict-free with `main`. Label stays **Implemented but unvalidated** (recorded-data honesty eval pending). |
| `ff44a12`: `src/bg/learn/arrival_backtest.py` + test | **not a bug** | Conflict-free 25-line diff reporting `false_imminent_per_call` and `correct_no_today_per_call` (`None` when 0 calls, JSON-safe). |

Before merging `codex/*`: resolve the 3 conflicts, fix `world.traffic` exposure, run full `pytest`, `tests/test_hidden_truth.py` with `BG_WALL_PATHS=src/bg/learn:scripts/learn:src/bg/audit`, `tests/test_snapshot.py`, and a paired v4 dev run.

## 6. Blockers & next steps
- **Blocker for Part 3 headline run:** user approval of the DRAFT 180-run registration (`docs/acceptance_log.md`, ~8–10 h at 10 workers).
- **Caveat on `N_min = 14,000`:** sits at the top of the tested bracket (`6,000–14,000`); totals above 14,000 were not checked.
- **Next light/dev steps while waiting:** update stale `43–52` wording in `CLAUDE.md`/`AGENTS.md`/ADR 025; run Part 2c screening round 1 from `data/snapshots/` (`scripts/screen.py`); resolve and dev-test Codex branch merge when requested.
- **Unchanged/not checked:** full diffs of Codex's new offline modules (`cluster_plan.py`, `mpc_student.py`, `station_forecast.py`, `follow_through.py`), Codex branch test suite, and `docs/thesis_updates.md` (file does not exist in repo yet).

## 7. Verification
- `uv run ruff format --check scripts/warmup_library.py`: passed (1 file already formatted).
- `uv run ruff check scripts/warmup_library.py`: passed.
- `uv run pytest -q` (includes `tests/test_hidden_truth.py` and `tests/test_snapshot.py`): **172 passed, 2 skipped, 1 warning in 318.78 s**.

## 8. Follow-up fixes for `PART_2C_review.md` & screening round 1 prerequisites (2026-12-26)
- **`scripts/warmup_k.py`:** `pick_k()` now returns `None` instead of raising `StopIteration` when no trailing window stays within `±10%`; CLI prints `K = UNSETTLED (<n> seeds)` and omits `axvline` when `k is None`.
- **`scripts/warmup_library.py`:** added `meta_path_for()` and `is_ready()` so resume skips a `(packs, seed)` pair only when both `.pkl` and valid `.meta.json` exist and match `world`, `world_version`, `policy`, `crn`, `batteries`, `seed`, `drivers`, `stations`, and `days`. Failed workers now cause the parent to exit with code `1`. All **20 / 20** existing snapshots pass `is_ready` and were preserved untouched.
- **Regression tests:** added `tests/test_warmup_tools.py` (4 tests covering `UNSETTLED` handling, settled `K_MIN`, missing/corrupt/mismatched sidecars, and non-zero parent exit on worker failure while skipping ready pairs).
- **Checks passed:**
  - `uv run ruff format --check scripts/warmup_k.py scripts/warmup_library.py tests/test_warmup_tools.py`: passed.
  - `uv run ruff check scripts/warmup_k.py scripts/warmup_library.py tests/test_warmup_tools.py`: passed.
  - `EXISTING_20_READY = 20 / 20`.
  - `BG_WALL_PATHS=src/bg/learn:scripts/learn uv run pytest tests/test_hidden_truth.py tests/test_warmup_tools.py -q`: **18 passed in 176.65 s**.
  - `uv run pytest -q`: **176 passed, 2 skipped, 1 warning in 298.32 s**.
- **Screening round 1 prerequisites — NOT MET (not registered, not started):**
  1. **Warm-up `K` unsettled:** S12 note 1 requires rechecking `K` on the `N_min` world using the registered 7-increment trailing window before settling `K`. Both `14,000` (`38.05` vs `37.981`) and `17,500` (`40.45` vs `37.644`) only have 6 daily increments from the 7-day warm-up runs and return `UNSETTLED`. Longer (≥ 14–21 d) v4 baseline runs are needed first.
  2. **`N_min = 14,000` boundary:** sits at the top of the tested `6,000–14,000` bracket; larger totals untested.
  3. **Environment & study config:** `optuna` is in optional group `tune` (`uv run --group tune`, verified working offline; `champion_params()` matches `config/tuning_space.yaml`). No concrete round-1 study size (packs, seeds, trial count, workers) is registered yet (~1.5–2 h estimated for 30 trials × 3 seeds × `max_days=27` at 14k packs).
- **Provenance & separation:** `df70b9d` kept separate (not merged into `main`). The 180-run headline `DRAFT` in `docs/acceptance_log.md` remains pending user approval.
