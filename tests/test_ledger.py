"""Ledger unit tests: estimator, attribution, owners, peer groups, windowing, independence."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from bg.common.weather import Weather
from bg.ledger.attribution import (
    BUCKET_CHARGER,
    BUCKET_ROAD,
    BUCKET_SHELF,
    REASON_OWNER,
    REASONS,
    Intervals,
    ReferenceParams,
    attribute,
)
from bg.ledger.engine import STATE_INDEX, LedgerEngine
from bg.ledger.estimator import EstimatorParams, calendar_fade, cycle_fade, dod_factor
from bg.ledger.scores import ScoreParams, peer_groups, peer_ratio, score_drivers, score_shops
from bg.ledger.worker import ledger_rows

R = {r: i for i, r in enumerate(REASONS)}
CAP = 50.0
T0 = datetime(2026, 5, 10, tzinfo=UTC).timestamp()


@pytest.fixture(scope="module")
def ep(params):
    return EstimatorParams.from_params(params)


@pytest.fixture(scope="module")
def rp(params):
    return ReferenceParams.from_params(params)


# ------------------------------------------------------------------ estimator monotonicity


def test_hotter_means_more_fade(ep):
    temps = np.array([20.0, 30.0, 40.0, 50.0])
    cal = calendar_fade(ep, temps, 80.0, 1.0, 365.0)
    cyc = cycle_fade(ep, temps, 1.0, 25.0, 0.5, CAP, 365.0)
    assert np.all(np.diff(cal) > 0)
    assert np.all(np.diff(cyc) > 0)


def test_higher_shelf_soc_means_more_calendar_fade(ep):
    socs = np.array([10.0, 30.0, 60.0, 100.0])
    assert np.all(np.diff(calendar_fade(ep, 35.0, socs, 1.0, 365.0)) > 0)


def test_depth_of_discharge_is_off_by_default(ep, rp):
    """Schimpe et al. 2018 find no cycle-depth effect, so DoD stress is behind a flag (off)."""
    socs = np.array([30.0, 20.0, 10.0, 3.0, 0.0])
    assert not ep.dod_enabled
    assert np.all(dod_factor(ep, socs) == 1.0)
    iv = _one(BUCKET_ROAD, soc0=6, soc1=3)
    iv.bucket = iv.bucket.astype(int)
    assert attribute(iv, ep, rp, CAP).parts[0, R["DEEP_DISCHARGE"]] == 0


def test_deeper_discharge_means_more_cycle_fade_when_enabled(ep):
    on = replace(ep, dod_enabled=True)
    socs = np.array([30.0, 20.0, 10.0, 3.0, 0.0])  # deeper ->
    cyc = cycle_fade(on, 30.0, dod_factor(on, socs), 10.0, 0.2, CAP, 365.0)
    assert np.all(np.diff(cyc) >= 0)
    assert cyc[-1] > cyc[0]


def test_younger_packs_wear_more_per_cycle(ep):
    ages = np.array([30.0, 365.0, 700.0])
    assert np.all(np.diff(cycle_fade(ep, 30.0, 1.0, 10.0, 0.5, CAP, ages)) < 0)


def test_more_throughput_and_c_rate_mean_more_cycle_fade(ep):
    assert cycle_fade(ep, 30.0, 1.0, 20.0, 0.5, CAP, 365.0) > cycle_fade(
        ep, 30.0, 1.0, 10.0, 0.5, CAP, 365.0
    )
    assert cycle_fade(ep, 30.0, 1.0, 10.0, 1.5, CAP, 365.0) > cycle_fade(
        ep, 30.0, 1.0, 10.0, 0.5, CAP, 365.0
    )


# ------------------------------------------------------------------ attribution


def _random_intervals(n: int, seed: int = 0) -> Intervals:
    g = np.random.default_rng(seed)
    soc0 = g.uniform(0, 100, n)
    return Intervals(
        bucket=g.integers(0, 3, n),
        dt_s=g.uniform(30, 1800, n),
        temp_c=g.uniform(15, 65, n),
        soc0=soc0,
        soc1=np.clip(soc0 + g.normal(0, 5, n), 0, 100),
        ah=g.uniform(0, 30, n),
        load_ratio=g.uniform(0.6, 1.8, n),
        ambient_c=g.uniform(15, 45, n),
        full_for_s=g.uniform(0, 4 * 3600, n),
        off_charger_s=g.uniform(0, 4 * 3600, n),
        age_days=g.uniform(1, 800, n),
    )


def test_wear_is_conserved_per_interval(ep, rp):
    iv = _random_intervals(20_000)
    a = attribute(iv, ep, rp, CAP)
    assert np.all(a.parts >= 0)
    assert np.all(a.unavoidable >= -1e-15)
    assert np.allclose(a.unavoidable + a.parts.sum(1), a.total, rtol=1e-12, atol=1e-18)


def test_reasons_only_appear_in_their_bucket(ep, rp):
    iv = _random_intervals(5_000, seed=1)
    a = attribute(iv, ep, rp, CAP)
    allowed = {
        BUCKET_ROAD: {"DEEP_DISCHARGE", "OVERLOAD"},
        BUCKET_CHARGER: {"HOT_CHARGE", "FAST_CHARGE"},
        BUCKET_SHELF: {"HOT_SHELF", "FULL_DWELL"},
    }
    for bk, ok in allowed.items():
        m = iv.bucket == bk
        for r, i in R.items():
            if r not in ok:
                assert np.all(a.parts[m, i] == 0), (bk, r)


def _one(bucket, **kw) -> Intervals:
    base = dict(
        bucket=bucket, dt_s=300.0, temp_c=30.0, soc0=60.0, soc1=58.0, ah=1.0,
        load_ratio=1.0, ambient_c=30.0, full_for_s=0.0, age_days=300.0, off_charger_s=np.inf,
    )  # fmt: skip
    base.update(kw)
    return Intervals(**{k: np.atleast_1d(np.asarray(v, dtype=float)) for k, v in base.items()})


def test_good_behaviour_has_no_avoidable_wear(ep, rp):
    for iv in (
        _one(BUCKET_ROAD, soc0=60, soc1=58, load_ratio=0.9),
        _one(BUCKET_CHARGER, temp_c=34, ambient_c=30, ah=1.0, soc0=50, soc1=52),
        _one(BUCKET_SHELF, temp_c=29, ambient_c=30, soc0=40, soc1=40, ah=0),
    ):
        iv.bucket = iv.bucket.astype(int)
        assert attribute(iv, ep, rp, CAP).avoidable[0] == 0


def test_bad_behaviour_gets_the_right_reason(ep, rp):
    cases = [
        (_one(BUCKET_ROAD, load_ratio=1.5), "OVERLOAD"),
        (_one(BUCKET_CHARGER, temp_c=60, ambient_c=30, soc0=50, soc1=54), "HOT_CHARGE"),
        (_one(BUCKET_CHARGER, ah=12.0, soc0=50, soc1=74), "FAST_CHARGE"),
        (_one(BUCKET_SHELF, temp_c=42, ambient_c=30, soc0=40, soc1=40, ah=0), "HOT_SHELF"),
        (_one(BUCKET_SHELF, soc0=100, soc1=100, ah=0, full_for_s=3 * 3600), "FULL_DWELL"),
    ]
    deep = (_one(BUCKET_ROAD, soc0=6, soc1=3), "DEEP_DISCHARGE")
    for (iv, reason), e in [*((c, ep) for c in cases), (deep, replace(ep, dod_enabled=True))]:
        iv.bucket = iv.bucket.astype(int)
        a = attribute(iv, e, rp, CAP)
        assert a.parts[0, R[reason]] > 0, reason
        assert a.parts[0].argmax() == R[reason], reason


def test_full_dwell_waits_for_the_grace_period(ep, rp):
    short = _one(BUCKET_SHELF, soc0=100, soc1=100, ah=0, full_for_s=0.5 * rp.grace_s)
    short.bucket = short.bucket.astype(int)
    assert attribute(short, ep, rp, CAP).parts[0, R["FULL_DWELL"]] == 0


# ------------------------------------------------------------------ owner mapping


def test_reason_owners():
    assert dict(zip(REASONS, REASON_OWNER, strict=True)) == {
        "DEEP_DISCHARGE": "driver",
        "OVERLOAD": "driver",
        "HOT_CHARGE": "shop",
        "FAST_CHARGE": "policy",
        "HOT_SHELF": "shop",
        "FULL_DWELL": "policy",
    }


def _engine(params, n=3, segments=None):
    w = Weather(params, 5.5)
    return LedgerEngine(
        params,
        w.ambient_at,
        [f"B{i}" for i in range(n)],
        np.full(n, T0 - 300 * 86400),
        segments or {"D1": "E_RICKSHAW", "D2": "DELIVERY_2W"},
    )


def _sample(engine, b, t, soc, temp, state, station=None, odo=None, emit_from=-np.inf):
    return engine.process(
        b=np.array([b]),
        ts=np.array([float(t)]),
        soc=np.array([float(soc)]),
        temp=np.array([float(temp)]),
        state=np.array([STATE_INDEX[state]]),
        station=engine.stations.many([station]),
        odo=np.array([np.nan if odo is None else float(odo)]),
        soh=np.array([95.0]),
        cap_ah=CAP,
        emit_from=emit_from,
    )


def test_owner_mapping_in_ledger_rows(params):
    sp = ScoreParams.from_params(params)
    eng = _engine(params)
    eng.on_handouts(["B0"], ["D1"], np.array([T0 - 60]))
    batches = []
    # B0: driven hard by D1 (deep + overloaded; only the overload counts), ending at 2 %
    batches.append(_sample(eng, 0, T0, 8, 32, "ON_VEHICLE", odo=1000))
    batches.append(_sample(eng, 0, T0 + 600, 2, 33, "ON_VEHICLE", odo=1001))
    # B1: hot shelf at S1, sitting full for hours
    for k in range(8):
        batches.append(_sample(eng, 1, T0 + k * 1500, 100, 48, "ON_SHELF", station="S1"))
    from bg.ledger.worker import _concat

    ib = _concat([x for x in batches if x.n])
    rows = ledger_rows(ib, eng, (datetime.now(UTC), datetime.now(UTC)), sp, "baseline")
    by = {(r[0], r[6]): r for r in rows}
    over = by[("B0", "OVERLOAD")]
    assert over[4:6] == ("driver", "D1") and over[11] == "D1"
    assert ("B0", "DEEP_DISCHARGE") not in by  # DoD off (Schimpe et al. 2018)
    assert by[("B1", "HOT_SHELF")][4:6] == ("shop", "S1")
    assert by[("B1", "FULL_DWELL")][4:6] == ("policy", "baseline")
    unav = by[("B0", "UNAVOIDABLE")]
    assert unav[4:6] == ("environment", None) and unav[8] == 0.0 and unav[12] == pytest.approx(1.0)
    # conservation through the row explosion
    assert sum(r[7] for r in rows) == pytest.approx(ib.total.sum(), rel=1e-12)


def test_holder_lookup_is_time_aware(params):
    eng = _engine(params)
    eng.on_handouts(["B0", "B0"], ["D2", "D1"], np.array([T0 + 100.0, T0]))  # out of order
    got = eng.holder_at(np.array([0, 0, 0]), np.array([T0 - 1, T0 + 50, T0 + 200]))
    d1, d2 = eng.drivers.index["D1"], eng.drivers.index["D2"]
    assert got.tolist() == [-1, d1, d2]


# ------------------------------------------------------------------ peer normalisation


def test_peer_groups_merge_small_groups():
    fine = np.array([1, 1, 1, 2, 3, 3, 3])
    coarse = np.array([9, 9, 9, 9, 9, 9, 9])
    gid = peer_groups([fine, coarse], min_group=3)
    assert gid[0] == gid[1] == gid[2]
    assert gid[4] == gid[5] == gid[6]
    assert gid[3] not in (gid[0], gid[4])  # fell back to the coarse level


def test_peer_ratio_removes_conditions(params):
    """Same behaviour in harsher conditions doubles everyone's wear; the referee sees equals."""
    sp = ScoreParams.from_params(params)
    g = np.random.default_rng(3)
    n = 400
    behaviour = g.lognormal(0, 0.3, n)
    hot = np.arange(n) >= n // 2
    km = np.full(n, 100.0)
    avoid = behaviour * km * 1e-6 * np.where(hot, 2.0, 1.0)
    amb = np.where(hot, 40.0, 28.0)
    ds = score_drivers(km, avoid, avoid * 5, np.zeros(n), np.zeros(n), amb, np.full(n, 95.0), sp)
    # Without the referee, hot drivers dominate the worst decile; with it they don't.
    worst = np.argsort(-ds.ratio_raw)[: n // 10]
    assert hot[worst].mean() > 0.9
    worst_ref = np.argsort(-ds.ratio)[: n // 10]
    assert 0.2 < hot[worst_ref].mean() < 0.8
    order_hot = np.argsort(ds.ratio[hot])
    assert np.array_equal(order_hot, np.argsort(behaviour[hot]))


def test_more_km_never_lowers_coins(params):
    sp = ScoreParams.from_params(params)
    one = np.zeros(1)
    a = score_drivers([100.0], [1e-4], [1e-2], one, one, [30.0], [95.0], sp)
    b = score_drivers([200.0], [2e-4], [2e-2], one, one, [30.0], [95.0], sp)
    assert b.coins[0] >= a.coins[0] > 0


def test_shop_care_score(params):
    """care = clip(1 - 0.5 x ratio to the frozen reference median, 0, 1)."""
    sp = ScoreParams.from_params(params)
    ss = score_shops([0.0, 1.0, 2.0, 10.0], [100, 100, 100, 100], [0, 0, 0, 0], [0] * 4, sp)
    assert ss.care[0] == 1.0 and ss.care[3] == 0.0
    assert np.all(np.diff(ss.care) <= 0)
    # the median shop (per swap 0.015 = reference median) scores 0.5
    ref = {0: 0.015}
    ss = score_shops([1.5, 0.0, 3.0, 6.0], [100] * 4, [0] * 4, [1] * 4, sp, reference=ref)
    assert ss.care.tolist() == pytest.approx([0.5, 1.0, 0.0, 0.0])


def test_care_reference_is_frozen_from_the_baseline_period(params):
    """Week 1 sets the reference; if every shop doubles its wear in week 2, every care
    score drops (a moving median would have hidden it)."""
    sp = ScoreParams.from_params(params)
    w1 = np.array([1.0, 2.0, 3.0, 4.0])
    ss = score_shops(
        np.r_[w1, 2 * w1], [10] * 8, [0] * 8, [0] * 4 + [1] * 4, sp
    )  # reference = week-1 median 2.5 (per swap 0.25)
    assert np.all(ss.care[4:] < ss.care[:4])
    assert np.allclose(ss.peer_median, 0.25)


def test_peer_ratio_zero_median_is_finite():
    r, _ = peer_ratio(np.array([0.0, 0.0, 0.0, 1.0]), np.zeros(4, dtype=int))
    assert np.all(np.isfinite(r))


# ------------------------------------------------------------------ windowing / idempotency


def _stream(n_b=20, hours=6, seed=5):
    g = np.random.default_rng(seed)
    states = ["ON_VEHICLE", "ON_SHELF", "CHARGING"]
    out = []
    for k in range(int(hours * 12)):
        t = T0 + k * 300
        for b in range(n_b):
            st = states[(b + k // 12) % 3]
            out.append(
                (b, t + b, g.uniform(5, 100), g.uniform(25, 50), st,
                 None if st == "ON_VEHICLE" else f"S{b % 4}",
                 1000 + k * 2.0 if st == "ON_VEHICLE" else None)
            )  # fmt: skip
    return out


def _run(params, stream, window=None, lookback=3 * 3600):
    eng = _engine(params, n=20)
    tot = 0.0
    for b, t, soc, temp, st, stn, odo in stream:
        if window and not (window[0] - lookback <= t < window[1]):
            continue
        ib = _sample(eng, b, t, soc, temp, st, stn, odo, emit_from=window[0] if window else -1e18)
        tot += ib.total.sum()
    return tot


def test_windows_partition_the_stream_exactly(params):
    """Booking by window (with lookback) == one pass: nothing double-counted or lost."""
    stream = _stream()
    whole = _run(params, stream)
    edges = [T0 + h * 3600 for h in range(0, 7)]
    by_window = sum(
        _run(params, stream, (a, z)) for a, z in zip(edges[:-1], edges[1:], strict=True)
    )
    assert by_window == pytest.approx(whole, rel=1e-12)


def test_rerunning_a_window_gives_identical_results(params):
    stream = _stream()
    w = (T0 + 3600, T0 + 7200)
    assert _run(params, stream, w) == _run(params, stream, w)


# ------------------------------------------------------------------ independence guard


def test_ledger_never_reads_the_truth():
    root = Path(__file__).resolve().parents[1] / "src" / "bg"
    forbidden = re.compile(
        r"bg\.sim|aging_truth|shelf_temp_offset|load_factor|swap_threshold|\"aging\.|'aging\."
    )
    files = [*(root / "ledger").glob("*.py"), root / "api" / "routes" / "ledger.py"]
    for f in files:
        hits = forbidden.findall(f.read_text(encoding="utf-8"))
        assert not hits, f"{f.name} references hidden simulator state: {hits}"


def test_weather_vectorised_matches_scalar(params):
    w = Weather(params, 5.5)
    ts = np.array([T0 + k * 5000.0 for k in range(60)])
    vec = w.ambient_at(ts)
    sca = [w.ambient_c(datetime.fromtimestamp(t, UTC)) for t in ts]
    assert np.allclose(vec, sca)
    days = {round(w.anomaly_c(d), 6) for d in range(739_000, 739_030)}
    assert len(days) > 20  # anomalies vary day to day


def test_bad_actors_are_planted(sim_cfg, params):
    from bg.sim.policies.baseline import BaselinePolicy
    from bg.sim.world import World
    from tests.conftest import START

    cfg = dict(sim_cfg["bad_actors"], enabled=True)
    w = World(sim_cfg, params, BaselinePolicy(params), START, 2000, 7, cfg)
    plain = World(sim_cfg, params, BaselinePolicy(params), START, 2000, 7)
    bd, bs = w.answer_key["bad_drivers"], w.answer_key["bad_stations"]
    assert len(bd) == round(w.drivers.n * 0.05) and len(bs) >= 1
    assert np.all(w.drivers.threshold_soc[bd] == 3.0)
    assert np.all(w.drivers.load_factor[bd] == 1.5)
    assert np.allclose(w.stations.shelf_offset_c[bs], plain.stations.shelf_offset_c[bs] + 10)
    assert np.all(w.plug_rest_s[bs] == 0) and np.all(np.delete(w.plug_rest_s, bs) > 0)
    others = np.setdiff1d(np.arange(w.drivers.n), bd)
    assert np.array_equal(w.drivers.threshold_soc[others], plain.drivers.threshold_soc[others])


def test_normal_post_charge_heat_is_not_the_shops(ep, rp):
    """A pack just off the charger is warm; that decaying heat isn't shop heat."""
    hot_now = _one(BUCKET_SHELF, temp_c=40, ambient_c=30, soc0=40, soc1=40, ah=0)
    just_off = _one(BUCKET_SHELF, temp_c=40, ambient_c=30, soc0=40, soc1=40, ah=0, off_charger_s=60)
    for iv in (hot_now, just_off):
        iv.bucket = iv.bucket.astype(int)
    assert attribute(hot_now, ep, rp, CAP).parts[0, R["HOT_SHELF"]] > 0
    assert attribute(just_off, ep, rp, CAP).parts[0, R["HOT_SHELF"]] == 0
