"""Hidden-truth wall: bot personalities, trust, shop traits, the fraud key, story logs and
ageing truth live only in src/bg/sim/. Guardian reads swap records, telemetry, offers and
reports. Static import/attribute check plus runtime guards."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "bg"
# Extra code the wall also checks (Guardian-side scripts, Codex work). Point it at any new
# module or folder with BG_WALL_PATHS="path/a.py:path/dir" (os.pathsep-separated).
EXTRA_ROOTS = [ROOT / "scripts" / "learn"] + [
    Path(x) if Path(x).is_absolute() else ROOT / x
    for x in os.environ.get("BG_WALL_PATHS", "").split(os.pathsep)
    if x
]
HIDDEN_MODULES = ("bg.sim.v2", "bg.sim.aging_truth")
HIDDEN_ATTRS = {
    "truth",
    "subscriber",
    "ripple",
    "_crn",
    "rng_v2",
    "reliab",
    "booking",
    "reserved",
    "pause_from",
    "pause_to",
    "lapsed",
    "late_stats",
    "life_stats",
    "ewa_A",
    "ewa_N",
    "kept_n",
    "handoff_days",
    "answer_key",
    "last_wear",
    "initial_soh",
    "mfg_soh_offset",
    "threshold_soc",
    "load_factor",
    "daily_km",
    "wh_per_km",
    "rigidity",
    "vot",
    "trust",
    "story",
    "seg3",
    "min_chaser",
    "window_pref",
    "res_lat",
    "res_lon",
    "corridor",
    "shops",
    "_cor",
    "fraud",
    "day_mult",
    "day_mult_log",
}
# Files outside src/bg/sim that may touch hidden truth, and why (wall debt is listed too).
ALLOWED = {
    "api/v1/sim_story.py": "sim_only endpoint (story log); never called by Guardian",
    "demo/record.py": "evaluation harness: scores both sides against the truth",
    "live/sim_service.py": "runs the simulator",
    "fleet/registry.py": "initial SoH at commissioning = the maker's test record",
    "loyalty/sim.py": "v1 loyalty driver-response simulation (wall debt; unused by v2)",
}


def _files():
    for p in SRC.rglob("*.py"):
        rel = p.relative_to(SRC).as_posix()
        if not rel.startswith("sim/") or rel.startswith("sim/policies/"):  # W1: Guardian
            yield rel, ast.parse(p.read_text(encoding="utf-8"))
    for r in EXTRA_ROOTS:
        for p in [r] if r.is_file() else sorted(r.rglob("*.py")) if r.is_dir() else []:
            rel = p.relative_to(ROOT).as_posix() if p.is_relative_to(ROOT) else p.as_posix()
            yield rel, ast.parse(p.read_text(encoding="utf-8"))


def test_no_hidden_imports_outside_sim():
    bad = []
    for rel, tree in _files():
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            for n in names:
                if n.startswith(HIDDEN_MODULES) and rel not in ALLOWED:
                    bad.append(f"{rel}: imports {n}")
    assert not bad, bad


def test_no_hidden_attribute_reads_outside_sim():
    bad = []
    for rel, tree in _files():
        if rel in ALLOWED:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in HIDDEN_ATTRS:
                bad.append(f"{rel}:{node.lineno} .{node.attr}")
    assert not bad, bad


def test_guardian_never_calls_sim_only_routes():
    bad = []
    for p in SRC.rglob("*.py"):
        rel = p.relative_to(SRC).as_posix()
        if rel.startswith("sim/") or rel in ("api/v1/sim_story.py", "api/main.py"):
            continue
        txt = p.read_text(encoding="utf-8")
        if "/v1/sim/bots" in txt or "sim_story" in txt:
            bad.append(rel)
    assert not bad, bad


def test_guardian_imports_do_not_load_hidden_modules():
    code = (
        "import sys; import bg.scheduler.core, bg.scheduler.offer, bg.forecast.model, "
        "bg.loyalty.nudges, bg.ledger.engine, bg.sim.policies.scheduler; "
        "bad=[m for m in sys.modules if m.startswith(('bg.sim.v2','bg.sim.aging_truth'))]; "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


def test_runtime_guard_blocks_policy_reads():
    from bg.common.config import load_params, load_sim_config
    from bg.sim.policies.baseline import BaselinePolicy
    from bg.sim.v2.guard import HiddenTruthError, WorldView
    from bg.sim.v2.world import WorldV2

    cfg, p = load_sim_config(), load_params()
    w = WorldV2("gurugram", cfg, p, BaselinePolicy(p), datetime(2027, 2, 1, tzinfo=UTC), 600, 3)
    v = WorldView(w)
    assert v.drivers.home is w.drivers.home and v.soc is w.soc
    for name in ("truth", "trust", "shops", "story", "answer_key", "last_wear"):
        with pytest.raises(HiddenTruthError):
            getattr(v, name)
    for name in ("threshold_soc", "vot", "rigidity", "corridor", "daily_km"):
        with pytest.raises(HiddenTruthError):
            getattr(v.drivers, name)


def test_scheduler_runs_behind_the_wall():
    """Guardian (OvernightScheduler) plans a v2 day through the guard without touching
    hidden truth (a HiddenTruthError would fail the run)."""
    from bg.common.config import load_params, load_sim_config
    from bg.sim.policies.scheduler import OvernightScheduler
    from bg.sim.v2.world import WorldV2

    cfg, p = load_sim_config(), load_params()
    w = WorldV2(
        "gurugram",
        cfg,
        p,
        OvernightScheduler(p),
        datetime(2027, 2, 1, tzinfo=UTC),
        800,
        5,
        story=False,
    )
    for _ in range(int(86400 / 120)):
        w.step(120)
    assert w.counters.swaps > 0


def test_scenario_api_sees_no_world():
    """Codex's scenario API (Session 10) takes Guardian's forecaster, never a world, and its
    module is inside the scanned roots (src/bg, outside sim/)."""
    import inspect

    from bg.brain import forecast

    assert "world" not in inspect.signature(forecast.sample_demand_scenarios).parameters
    assert "world" not in inspect.getsource(forecast)
    assert Path(forecast.__file__).resolve().is_relative_to(ROOT / "src" / "bg")


def test_lost_demand_hook_passes_the_guarded_view():
    """Observable lost demand (Session 10) reaches the policy through the wall."""
    from bg.common.config import load_params, load_sim_config
    from bg.sim.policies.baseline import BaselinePolicy
    from bg.sim.v2.guard import HiddenTruthError, WorldView
    from bg.sim.v2.world import WorldV2

    seen = []

    class Listener(BaselinePolicy):
        def on_lost_demand(self, world, station, now, kind, amount):
            seen.append((type(world), station, kind, amount))
            with pytest.raises(HiddenTruthError):
                _ = world.truth

    cfg, p = load_sim_config(), load_params()
    w = WorldV2("gurugram", cfg, p, Listener(p), datetime(2027, 2, 1, tzinfo=UTC), 600, 3)
    w._tell_lost(0, "failed", 1.0)
    assert seen == [(WorldView, 0, "failed", 1.0)]


def test_mpc_planner_sees_only_the_guarded_view():
    """Lane A scenario-MPC (Session 10): the planner plans a station through WorldView (a
    hidden read raises), and its modules never name a hidden world attribute."""
    import re

    from bg.brain.forecast import StationForecaster
    from bg.brain.mpc import model, planner
    from bg.common.config import load_params, load_sim_config
    from bg.sim.policies.baseline import BaselinePolicy
    from bg.sim.v2.guard import HIDDEN, WorldView
    from bg.sim.v2.world import WorldV2

    for mod in (model, planner):
        src = Path(mod.__file__).read_text(encoding="utf-8")
        used = set(re.findall(r"world\.(\w+)", src))
        assert not used & set(HIDDEN), used & set(HIDDEN)
    cfg, p = load_sim_config(), load_params()
    start = datetime(2027, 2, 1, tzinfo=UTC)
    w = WorldV2("gurugram", cfg, p, BaselinePolicy(p), start, 600, 3)
    fc = StationForecaster(int(w.stations.n), days=7)
    for d in range(8):
        for h in range(24):
            for s in range(int(w.stations.n)):
                fc.observe(s, d, h, 1.0)
    fc.roll(8, 0)
    pl = planner.MPCPlanner(p)
    pl.k.n_scenarios, pl.k.horizon_slots = 3, 8
    v = WorldView(w)
    for s in range(int(w.stations.n)):
        out = pl.plan_station(v, start, fc, s, 20.0)
        assert out is None or all(b in w.inventory.waiting[s] for b in out)


# ---- Session 11, code review 1: W1 (policies scanned above), W2 (whitelist), W3 (hours)
ESCAPES = {"_w", "_o", "_ok", "nudger_raw", "guardian", "__getattribute__", "__dict__"}
# bg/loyalty/nudges.py reads world.policy.fc (v1 path, never attached to a v2 world; under
# v2 it would raise at runtime because `policy` is not in the observation API).


def test_guardian_code_uses_no_escape_hatches():
    bad = []
    for rel, tree in _files():
        if rel in ALLOWED:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in ESCAPES:
                bad.append(f"{rel}:{node.lineno} .{node.attr}")
    assert not bad, bad


def test_worldview_is_a_read_only_whitelist():
    from bg.common.config import load_params, load_sim_config
    from bg.sim.policies.baseline import BaselinePolicy
    from bg.sim.v2.guard import HiddenTruthError, WorldView
    from bg.sim.v2.world import WorldV2

    cfg, p = load_sim_config(), load_params()
    w = WorldV2("gurugram", cfg, p, BaselinePolicy(p), datetime(2027, 2, 1, tzinfo=UTC), 600, 3)
    v = WorldView(w)
    for name in (
        "_w",
        "guardian",
        "policy",
        "nudger_raw",
        "offer_log",
        "promise",
        "will_z",
        "closures",
        "events",
        "rng",
    ):
        with pytest.raises(HiddenTruthError):
            getattr(v, name)
    for name in ("demand_weight", "shelf_offset_c"):
        with pytest.raises(HiddenTruthError):
            getattr(v.stations, name)
    with pytest.raises(HiddenTruthError):
        v.soc = None
    with pytest.raises(HiddenTruthError):
        v.drivers._o  # noqa: B018
    # W3: Guardian sees the published hours minus announced closures, not the shops' state
    w.closures.append(
        {"station": 0, "start": w.now, "end": w.now + timedelta(hours=3), "announced_at": None}
    )
    assert v.open_mask(w.now)[0] == w.scheduled_open_mask(w.now)[0]
    assert not w.open_mask(w.now)[0]


@pytest.mark.parametrize(
    "flags",
    [
        None,
        {"shield": True, "rush_lock": True, "b3_newsvendor": True, "lost_demand": True},
        {"mpc": True},
    ],
)
def test_guardian_configs_run_behind_the_whitelist(flags):
    """Runtime check: a Guardian day (scheduler, nudges, brain flags, MPC) through the
    whitelist; any read outside the observation API raises HiddenTruthError."""
    from bg.brain.pipeline import BrainPolicy
    from bg.brain.rules import Costs
    from bg.common.config import load_params, load_sim_config
    from bg.sim.policies.scheduler import OvernightScheduler
    from bg.sim.v2.world import WorldV2

    cfg, p = load_sim_config(), load_params()
    pol = sched = OvernightScheduler(p)
    if flags:
        pol = BrainPolicy(pol, p, flags, Costs(pack_rupees=20000.0), False)
    w = WorldV2("gurugram", cfg, p, pol, datetime(2027, 2, 1, tzinfo=UTC), 800, 5, story=False)
    from bg.learn.nudge import NudgeEngine

    eng = NudgeEngine(p, "learn", 42)  # what --nudges full runs
    eng.planner = sched
    w.attach_nudger(eng)
    for _ in range(int(3 * 86400 / 120)):
        w.step(120)
    assert w.counters.swaps > 0
