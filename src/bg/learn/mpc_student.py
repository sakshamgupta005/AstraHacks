"""Learn first-step charge starts from the station MPC's own observable inputs."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from time import perf_counter

import lightgbm as lgb
import numpy as np
from numpy.typing import NDArray

from bg.brain.mpc.model import Knobs, StationState, build, solve
from bg.learn.forecasts import LGB


@dataclass(frozen=True, slots=True)
class MPCSnapshot:
    stock: StationState
    demand: NDArray[np.float64]  # forecast scenarios: scenario by decision slot
    rush: NDArray[np.bool_]
    hold_rupees_per_pack_slot: float
    # Recorded teacher outputs are labels only. None means replay the solver.
    start: tuple[int, ...] | None = None
    fallback: bool = False
    solve_s: float | None = None


def _check(snapshot: MPCSnapshot, knobs: Knobs) -> None:
    stock = snapshot.stock
    if snapshot.demand.shape != (knobs.n_scenarios, knobs.horizon_slots):
        raise ValueError(
            "demand scenarios must match the student's configured scenario count and horizon"
        )
    if snapshot.rush.shape != (knobs.horizon_slots,):
        raise ValueError("rush mask must match the decision horizon")
    if not np.isfinite(snapshot.demand).all() or (snapshot.demand < 0).any():
        raise ValueError("demand scenarios must contain finite, non-negative pack counts")
    if (
        not 0 <= len(stock.finishing) <= stock.chargers
        or stock.full_now < 0
        or stock.return_slots < 1
        or any(t < 0 for t in stock.finishing)
        or any(t < 1 for t in stock.waiting_slots)
    ):
        raise ValueError("invalid stock or charger occupancy")
    if len(stock.waiting_ids) != len(stock.waiting_slots) or len(set(stock.waiting_ids)) != len(
        stock.waiting_ids
    ):
        raise ValueError("waiting packs need unique IDs and charge durations")
    if (
        not np.isfinite(snapshot.hold_rupees_per_pack_slot)
        or snapshot.hold_rupees_per_pack_slot < 0
    ):
        raise ValueError("holding cost must be finite and non-negative")


def _pack_classes(snapshot: MPCSnapshot, horizon: int) -> dict[int, list[int]]:
    groups: dict[int, list[int]] = defaultdict(list)
    for pack, duration in zip(
        snapshot.stock.waiting_ids, snapshot.stock.waiting_slots, strict=True
    ):
        if duration < horizon:
            groups[duration].append(pack)
    return dict(sorted(groups.items()))


def _features(snapshot: MPCSnapshot, knobs: Knobs, groups: dict[int, list[int]]) -> np.ndarray:
    st = snapshot.stock
    horizon = knobs.horizon_slots
    path_order = np.lexsort(snapshot.demand[:, ::-1].T)
    shared = np.concatenate(
        (
            [st.chargers, st.full_now, st.return_slots, snapshot.hold_rupees_per_pack_slot],
            np.bincount(
                np.asarray(st.finishing, dtype=int).clip(max=horizon), minlength=horizon + 1
            ),
            np.bincount(
                np.asarray(st.waiting_slots, dtype=int).clip(max=horizon), minlength=horizon + 1
            ),
            snapshot.rush,
            snapshot.demand[path_order].ravel(),
        )
    )
    return np.stack(
        [np.concatenate(([duration, len(packs)], shared)) for duration, packs in groups.items()]
    )


def _teacher(snapshot: MPCSnapshot, knobs: Knobs) -> dict[int, int] | None:
    if snapshot.fallback:
        return None
    if snapshot.start is not None:
        groups = _pack_classes(snapshot, knobs.horizon_slots)
        selected = set(snapshot.start)
        free = snapshot.stock.chargers - sum(t > 0 for t in snapshot.stock.finishing)
        counts = {d: sum(pack in selected for pack in packs) for d, packs in groups.items()}
        if (
            len(selected) != len(snapshot.start)
            or sum(counts.values()) != len(selected)
            or len(selected) > free
        ):
            raise ValueError("invalid recorded MPC start IDs or charger capacity")
        return counts
    model, variables = build(
        snapshot.stock, snapshot.demand, snapshot.hold_rupees_per_pack_slot, snapshot.rush, knobs
    )
    solution, _ = solve(model, knobs)
    if solution is None:
        return None
    return {
        duration: int(round(solution[i]))
        for (duration, start), i in variables.items()
        if start == 0
    }


class MPCStudent:
    """LightGBM predicts pack starts by charge duration, using the teacher's state and forecast."""

    def __init__(self, training: Sequence[MPCSnapshot], knobs: Knobs) -> None:
        if knobs.horizon_slots < 2 or knobs.n_scenarios < 1:
            raise ValueError("need at least two slots and one demand scenario")
        self._knobs = replace(knobs)
        features = []
        labels: list[int] = []
        self.teacher_failures = 0
        for snapshot in training:
            _check(snapshot, knobs)
            groups = _pack_classes(snapshot, knobs.horizon_slots)
            if not groups:
                continue
            starts = _teacher(snapshot, knobs)
            if starts is None:
                self.teacher_failures += 1
                continue
            features.append(_features(snapshot, knobs, groups))
            labels.extend(starts[d] for d in groups)
        if len(labels) < 2:
            raise ValueError("training needs at least two usable station MPC charge-start labels")
        self.training_rows = len(labels)
        self._model = lgb.LGBMRegressor(
            objective="regression_l1",
            n_jobs=1,
            random_state=0,
            deterministic=True,
            force_col_wise=True,
            **LGB,
        ).fit(np.vstack(features), np.asarray(labels))

    def plan(self, snapshot: MPCSnapshot) -> tuple[int, ...]:
        """Propose pack IDs, bounded by physical charger capacity and waiting inventory."""
        _check(snapshot, self._knobs)
        groups = _pack_classes(snapshot, self._knobs.horizon_slots)
        free = snapshot.stock.chargers - sum(t > 0 for t in snapshot.stock.finishing)
        if not groups or not free:
            return ()
        values = self._model.booster_.predict(
            _features(snapshot, self._knobs, groups), num_threads=1
        )
        predictions = sorted(zip(values, groups, strict=True), key=lambda pair: (-pair[0], pair[1]))
        result: list[int] = []
        for count, duration in predictions:
            remaining = free - len(result)
            result.extend(groups[duration][: min(max(round(float(count)), 0), remaining)])
        return tuple(result)

    def evaluate(self, held_out: Sequence[MPCSnapshot]) -> dict[str, float | int | None]:
        """Score agreement and decision latency on caller-separated station snapshots."""
        teacher_ms = []
        recorded_solve_ms = []
        student_ms = []
        active = 0
        missed_active = 0
        exact = 0
        absolute_error = 0
        failures = 0
        under = 0
        over = 0
        for snapshot in held_out:
            _check(snapshot, self._knobs)
            started = perf_counter()
            expected = _teacher(snapshot, self._knobs)
            elapsed = (perf_counter() - started) * 1000.0
            if expected is None:
                failures += 1
                continue
            if snapshot.start is None:
                teacher_ms.append(elapsed)
            elif snapshot.solve_s is not None:
                if not np.isfinite(snapshot.solve_s) or snapshot.solve_s < 0:
                    raise ValueError("solve_s must be finite and nonnegative")
                recorded_solve_ms.append(snapshot.solve_s * 1000)
            started = perf_counter()
            actual = set(self.plan(snapshot))
            student_ms.append((perf_counter() - started) * 1000.0)
            groups = _pack_classes(snapshot, self._knobs.horizon_slots)
            if any(expected.values()):
                active += 1
                missed_active += int(not actual)
            difference = [
                sum(b in actual for b in packs) - expected[duration]
                for duration, packs in groups.items()
            ]
            misses = sum(-delta for delta in difference if delta < 0)
            extra = sum(delta for delta in difference if delta > 0)
            exact += int(misses == 0 and extra == 0)
            absolute_error += misses + extra
            under += misses
            over += extra
        if not student_ms:
            raise ValueError("no evaluable held-out station MPC decisions")
        n = len(student_ms)
        return {
            "scored": n,
            "teacher_failures": failures,
            "teacher_active_decisions": active,
            "student_idle_when_teacher_active": missed_active,
            "exact_start_class_share": exact / n,
            "mean_absolute_start_class_error": absolute_error / n,
            "mean_missing_starts": under / n,
            "mean_extra_starts": over / n,
            "teacher_median_ms": float(np.median(teacher_ms)) if teacher_ms else None,
            "recorded_solve_median_ms": (
                float(np.median(recorded_solve_ms)) if recorded_solve_ms else None
            ),
            "student_median_ms": float(np.median(student_ms)),
            "student_p95_ms": float(np.percentile(student_ms, 95)),
            "student_max_ms": max(student_ms),
            "student_at_or_above_10ms": sum(ms >= 10.0 for ms in student_ms),
        }
