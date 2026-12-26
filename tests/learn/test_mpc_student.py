from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from bg.brain.mpc.model import Knobs, StationState
from bg.learn.mpc_student import MPCSnapshot, MPCStudent, _features, _pack_classes, _teacher

KNOBS = Knobs(horizon_slots=6, n_scenarios=2, stockout_rupees=50.0)


def snapshot(*, arrivals=2, ready=0, finishing=(), chargers=1):
    demand = np.zeros((2, 6))
    demand[:, arrivals] = 1.0
    return MPCSnapshot(
        StationState(chargers, ready, list(finishing), [2], [101], return_slots=9),
        demand,
        np.zeros(6, dtype=bool),
        1.0,
    )


def test_student_teacher_labels_are_first_steps_from_the_station_mpc():
    assert _teacher(snapshot(arrivals=2), KNOBS) == {2: 1}
    assert _teacher(snapshot(arrivals=3), KNOBS) == {2: 0}
    assert _teacher(snapshot(arrivals=2, ready=1), KNOBS) == {2: 0}


def test_student_features_ignore_scenario_row_order_without_losing_path_information():
    observed = snapshot()
    demand = observed.demand.copy()
    demand[1, 2] = 2
    demand[1, 3] = 1
    a = replace(observed, demand=demand)
    b = replace(observed, demand=demand[::-1])
    groups = _pack_classes(a, KNOBS.horizon_slots)

    np.testing.assert_array_equal(_features(a, KNOBS, groups), _features(b, KNOBS, groups))


def test_student_reports_agreement_on_cases_supplied_separately_from_training():
    training = [snapshot(arrivals=2), snapshot(arrivals=3), snapshot(ready=1)]
    student = MPCStudent(training, KNOBS)

    report = student.evaluate([snapshot(arrivals=4), snapshot(finishing=[1])])

    assert student.training_rows == 3
    assert report["scored"] == 2
    assert report["teacher_failures"] == 0
    assert 0 <= report["exact_start_class_share"] <= 1
    assert report["teacher_median_ms"] >= 0 and report["student_median_ms"] >= 0


def test_student_proposal_cannot_overfill_chargers_or_use_out_of_horizon_packs(monkeypatch):
    student = MPCStudent([snapshot(), snapshot(arrivals=3)], KNOBS)
    monkeypatch.setattr(
        student,
        "_model",
        SimpleNamespace(booster_=SimpleNamespace(predict=lambda x, **_: np.full(len(x), 12.0))),
    )
    future = replace(
        snapshot(),
        stock=StationState(2, 0, [1], [3, 2, 6], [301, 201, 601], return_slots=9),
    )

    assert student.plan(future) == (201,)
    assert student.plan(snapshot(finishing=[1])) == ()
    with pytest.raises(ValueError, match="scenario count and horizon"):
        student.plan(replace(future, demand=future.demand[:, :5]))
    with pytest.raises(ValueError, match="at least two usable"):
        MPCStudent([snapshot()], KNOBS)


def test_exported_decisions_skip_solver_and_keep_failures_separate(tmp_path, monkeypatch):
    import json
    from dataclasses import asdict

    from scripts.learn.mpc_student_backtest import read_snapshots

    def unexpected_solve(*args):
        pytest.fail("recorded decisions must not invoke the solver")

    monkeypatch.setattr("bg.learn.mpc_student.solve", unexpected_solve)
    case = snapshot()
    row = {
        "run_id": "example",
        "stock": asdict(case.stock),
        "demand": case.demand.tolist(),
        "rush": case.rush.tolist(),
        "hold_rupees_per_pack_slot": 1.0,
        "solve_s": 0.25,
    }
    path = tmp_path / "decisions.jsonl"
    rows = [dict(row, start=[101]), dict(row, start=[]), dict(row, start=None, fallback=True)]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    _, samples = read_snapshots([path])
    student = MPCStudent(samples, KNOBS)
    assert student.training_rows == 2
    assert student.teacher_failures == 1
    result = student.evaluate(samples)
    assert result["scored"] == 2
    assert result["teacher_failures"] == 1
    assert result["teacher_median_ms"] is None
    assert result["recorded_solve_median_ms"] == 250
    for starts in [(999,), (101, 101)]:
        with pytest.raises(ValueError, match="invalid recorded"):
            _teacher(replace(case, start=starts), KNOBS)


def test_latency_limit_counts_exact_threshold_and_missed_active_decisions(monkeypatch):
    active = replace(snapshot(), start=(101,))
    idle = replace(snapshot(), start=())
    student = MPCStudent([active, idle], KNOBS)
    monkeypatch.setattr(student, "plan", lambda case: ())
    # Two timer pairs per check. Only the second pair measures the student.
    clock = iter([0, 0, 0, 0.010, 0, 0, 0, 0.002])
    monkeypatch.setattr("bg.learn.mpc_student.perf_counter", lambda: next(clock))
    report = student.evaluate([active, idle])
    assert report["teacher_active_decisions"] == 1
    assert report["student_idle_when_teacher_active"] == 1
    assert report["student_median_ms"] == 6
    assert report["student_p95_ms"] == pytest.approx(9.6)
    assert report["student_max_ms"] == 10
    assert report["student_at_or_above_10ms"] == 1


def test_backtest_checks_recorded_costs_even_with_matching_shapes(tmp_path):
    import json
    from dataclasses import asdict

    from scripts.learn.mpc_student_backtest import matching_knobs

    paths = [tmp_path / name / "mpc_decisions.jsonl" for name in ("fit", "dev")]
    for path in paths:
        path.parent.mkdir()
    first, second = [path.with_name("knobs.json") for path in paths]
    first.write_text(json.dumps(asdict(KNOBS)))
    with pytest.raises(ValueError, match="missing knobs"):
        matching_knobs(paths)
    second.write_text(first.read_text())
    assert matching_knobs(paths) == KNOBS
    second.write_text(json.dumps(asdict(replace(KNOBS, stockout_rupees=75))))
    with pytest.raises(ValueError, match="settings differ"):
        matching_knobs(paths, first)


def test_completed_runs_must_match_their_own_mpc_summary(tmp_path):
    import json
    from dataclasses import asdict

    from scripts.learn.mpc_student_backtest import read_snapshots

    path = tmp_path / "fixture" / "mpc_decisions.jsonl"
    path.parent.mkdir()
    summary = tmp_path / "fixture_run" / "brain.json"
    summary.parent.mkdir()
    case = snapshot()
    row = {
        "run_id": "fixture",
        "stock": asdict(case.stock),
        "demand": case.demand.tolist(),
        "rush": case.rush.tolist(),
        "hold_rupees_per_pack_slot": 1,
        "start": [],
        "fallback": False,
        "solve_s": 0.1,
    }
    path.write_text(json.dumps(row) + "\n")
    with pytest.raises(FileNotFoundError):
        read_snapshots([path], require_summary=True)
    summary.write_text(json.dumps({"mpc": {"solves": 2, "fails": 1}}))
    with pytest.raises(ValueError, match="expected 2 solves"):
        read_snapshots([path], require_summary=True)
    path.write_text(json.dumps(row) + "\n" + json.dumps(row))
    with pytest.raises(ValueError, match="0 failures"):
        read_snapshots([path], require_summary=True)
    failure = dict(row, fallback=True, start=None)
    path.write_text(json.dumps(row) + "\n" + json.dumps(failure))
    runs, rows = read_snapshots([path], require_summary=True)
    assert runs == {"fixture"}
    assert len(rows) == 2
    path.write_text(json.dumps(dict(row, run_id="other")))
    with pytest.raises(ValueError, match="line 1: run_id"):
        read_snapshots([path], require_summary=True)


def test_summary_mode_blocks_renamed_runs_with_the_same_seed(tmp_path, monkeypatch, capsys):
    import json
    import sys

    from scripts.learn.mpc_student_backtest import main

    for name in ("fit", "renamed"):
        run = tmp_path / (name + "_run")
        run.mkdir()
        (run / "meta.json").write_text(json.dumps({"seed": 105}))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "backtest",
            "--train",
            str(tmp_path / "fit" / "mpc_decisions.jsonl"),
            "--test",
            str(tmp_path / "renamed" / "mpc_decisions.jsonl"),
            "--require-summary",
        ],
    )
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    assert "seeds overlap: [105]" in capsys.readouterr().err
