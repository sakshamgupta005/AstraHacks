"""Fixture tests for the opt-in MPC JSONL logger."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np
import pytest

from bg.brain.forecast import StationForecaster
from bg.brain.mpc import planner as P
from bg.common.config import load_params

REQUIRED_KEYS = {
    "run_id",
    "stock",
    "demand",
    "rush",
    "hold_rupees_per_pack_slot",
    "start",
    "fallback",
    "solve_s",
}


def _fixture_world():
    return SimpleNamespace(
        stations=SimpleNamespace(n_chargers=np.array([4])),
        inventory=SimpleNamespace(
            ready=[{0}],
            charging=[{1}],
            waiting=[{2, 3}],
            free_chargers=[{0, 1, 2}],
        ),
        soc=np.array([99.0, 75.0, 40.0, 55.0]),
        local_hour=lambda _now: 9.0,
    )


def _fixture_fc():
    fc = StationForecaster(1)
    hist = np.full((1, 24), 2.0)
    hist[0, 9] = 6.0
    fc.hist.append(hist)
    return fc


def test_default_knobs_match_20x48x15():
    k = P.default_knobs()
    assert (k.n_scenarios, k.horizon_slots, k.slot_min) == (20, 48, 15.0)


def test_logger_requires_nonempty_run_id(tmp_path):
    p = load_params()
    with pytest.raises(ValueError, match="run_id"):
        P.MPCPlanner(p, log_dir=tmp_path)
    with pytest.raises(ValueError, match="run_id"):
        P.MPCPlanner(p, log_dir=tmp_path, run_id="")


def test_logger_preserves_decisions_and_writes_schema(tmp_path, monkeypatch):
    p = load_params()
    w, fc = _fixture_world(), _fixture_fc()
    now = datetime(2027, 2, 1, 3, 30, tzinfo=UTC)

    # Stub solve for deterministic active, idle, and failed decisions.
    outcomes = iter(["active", "idle", "fail"])

    def fake_solve(m, _k):
        mode = next(outcomes)
        if mode == "fail":
            return None, 0.12
        sol = np.zeros(len(m.c))
        if mode == "active":
            sol[0] = 1.0  # first decision var (t=0 start for first waiting class)
        return sol, 0.05

    monkeypatch.setattr(P, "solve", fake_solve)

    # Baseline (no logging)
    plain = P.MPCPlanner(p)
    res_plain = [plain.plan_station(w, now, fc, 0, 25.0) for _ in range(3)]

    # Reset stub and run identically with logging enabled
    outcomes = iter(["active", "idle", "fail"])
    logged = P.MPCPlanner(p, log_dir=tmp_path, run_id="v4_s702_test")
    res_logged = [logged.plan_station(w, now, fc, 0, 25.0) for _ in range(3)]

    assert res_logged == res_plain
    assert res_logged[1] == []
    assert res_logged[2] is None

    knobs = json.loads((tmp_path / "knobs.json").read_text(encoding="utf-8"))
    assert knobs == asdict(logged.k)

    lines = (tmp_path / "mpc_decisions.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    rows = [json.loads(line) for line in lines]

    for row in rows:
        assert set(row) == REQUIRED_KEYS
        assert row["run_id"] == "v4_s702_test"
        assert set(row["stock"]) == {
            "chargers",
            "full_now",
            "finishing",
            "waiting_slots",
            "waiting_ids",
            "return_slots",
        }
        assert len(row["demand"]) == 20 and all(len(d) == 48 for d in row["demand"])
        assert len(row["rush"]) == 48 and all(isinstance(x, bool) for x in row["rush"])
        assert isinstance(row["hold_rupees_per_pack_slot"], float)
        assert isinstance(row["solve_s"], float)
        assert isinstance(row["fallback"], bool)

    assert rows[0]["start"] == res_logged[0] and rows[0]["fallback"] is False
    assert rows[1]["start"] == [] and rows[1]["fallback"] is False
    assert rows[2]["start"] is None and rows[2]["fallback"] is True
    assert rows[2]["solve_s"] == 0.12


def test_logger_rejects_used_folder_and_preserves_files(tmp_path):
    p = load_params()
    knobs_p = tmp_path / "knobs.json"
    log_p = tmp_path / "mpc_decisions.jsonl"

    # Both exist
    knobs_p.write_text('{"keep": 1}', encoding="utf-8")
    log_p.write_text('{"keep": 2}\n', encoding="utf-8")
    with pytest.raises(FileExistsError):
        P.MPCPlanner(p, log_dir=tmp_path, run_id="reuse")
    assert knobs_p.read_text(encoding="utf-8") == '{"keep": 1}'
    assert log_p.read_text(encoding="utf-8") == '{"keep": 2}\n'

    # Only knobs.json exists
    log_p.unlink()
    with pytest.raises(FileExistsError):
        P.MPCPlanner(p, log_dir=tmp_path, run_id="reuse_knobs")
    assert knobs_p.read_text(encoding="utf-8") == '{"keep": 1}'
    assert not log_p.exists()

    # Only mpc_decisions.jsonl exists
    knobs_p.unlink()
    log_p.write_text('{"keep": 3}\n', encoding="utf-8")
    with pytest.raises(FileExistsError):
        P.MPCPlanner(p, log_dir=tmp_path, run_id="reuse_log")
    assert not knobs_p.exists()
    assert log_p.read_text(encoding="utf-8") == '{"keep": 3}\n'


def test_brain_policy_wires_mpc_logger_and_rejects_used_folder(tmp_path):
    from bg.brain.pipeline import BrainPolicy

    p = load_params()
    bp = BrainPolicy(
        SimpleNamespace(),
        p,
        flags={"mpc": True},
        mpc_log_dir=tmp_path,
        mpc_run_id="bp_s702",
    )
    assert bp.b_mpc_log_dir == tmp_path
    assert bp.b_mpc_run_id == "bp_s702"

    # Once a log file exists, constructing BrainPolicy fails immediately before simulation
    (tmp_path / "knobs.json").write_text("{}", encoding="utf-8")
    with pytest.raises(FileExistsError):
        BrainPolicy(
            SimpleNamespace(),
            p,
            flags={"mpc": True},
            mpc_log_dir=tmp_path,
            mpc_run_id="bp_s703",
        )
