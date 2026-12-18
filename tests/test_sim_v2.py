"""Simulation v2: cities as config, sources registry, bots, events, story log."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
import yaml

from bg.common.config import load_params, load_sim_config, project_root

T0 = datetime(2027, 2, 1, tzinfo=UTC)


def _world(n=800, seed=7, story=True):
    from bg.sim.policies.baseline import BaselinePolicy
    from bg.sim.v2.world import WorldV2

    cfg, p = load_sim_config(), load_params()
    return WorldV2("gurugram", cfg, p, BaselinePolicy(p), T0, n, seed, story=story)


def _run(w, hours, dt=120):
    for _ in range(int(hours * 3600 / dt)):
        w.step(dt)
    return w


def test_sources_registry_shape():
    raw = yaml.safe_load((project_root() / "config" / "sources.yaml").read_text(encoding="utf-8"))
    for g, items in raw.items():
        for k, e in items.items():
            assert {"value", "unit", "note"} <= set(e), f"{g}.{k}"
            assert bool(e.get("source_url")) or e.get("assumption") is True, f"{g}.{k}"
            assert str(e["note"]).strip() and "\n" not in str(e["note"]).strip(), f"{g}.{k}"


def test_cities_are_config_and_cached():
    for f in (project_root() / "config" / "cities").glob("*.yaml"):
        c = yaml.safe_load(f.read_text(encoding="utf-8"))
        if "osm_place" not in c:
            continue  # stations_manual files
        for k in ("name", "bbox", "timezone_offset_hours", "weather", "dates", "stations"):
            assert k in c, f"{f.name}: {k}"
        assert (project_root() / c["weather"]["csv"]).exists()
        assert (project_root() / c["cache_dir"] / "roads.npz").exists(), f"build {c['name']}"


def test_deterministic_and_pairs():
    a = _run(_world(), 14)
    b = _run(_world(), 14)
    assert a.counters.swaps == b.counters.swaps and a.v2 == b.v2
    assert a.v2["packs_moved"] == a.counters.swaps  # one swap record per pack
    erick = a.drivers.packs == 2
    assert (a.driver_batt2[erick] >= 0).all() and (a.driver_batt2[~erick] == -1).all()
    held = np.concatenate([a.driver_batt, a.driver_batt2[erick]])
    assert np.unique(held).size == held.size  # no pack in two vehicles


def test_trust_and_word_of_mouth():
    w = _world(story=False)
    drv = int(np.nonzero(w.drivers.packs == 2)[0][0])
    s = int(w.drivers.home[drv])
    mates = w.cor_mates[int(w.drivers.corridor[drv, 0])]
    before = w.trust[mates, s].copy()
    w._bad(drv, s, "test")
    assert w.trust[drv, s] < before[0] - 0.3
    others = mates[mates != drv]
    if others.size:
        assert (w.trust[others, s] < before[mates != drv]).all()


def test_affected_set_station_and_road():
    from bg.sim.v2.events import Event

    w = _world(story=False)
    s = int(np.bincount(w.drivers.home).argmax())
    aff = w.add_event(
        Event(
            "shop_closure",
            T0 + timedelta(hours=30),
            T0 + timedelta(hours=40),
            planned=True,
            station=s,
            announced_at=T0 + timedelta(hours=10),
        )
    )
    assert aff["stations"] == [s] and len(aff["alternatives"]) == 3 and s not in aff["alternatives"]
    d = np.hypot(w.stations.lat - w.stations.lat[s], w.stations.lon - w.stations.lon[s])
    assert aff["alternatives"] == [int(x) for x in np.argsort(d)[1:4]]
    assert set(np.nonzero(w.drivers.home == s)[0].tolist()) <= set(aff["drivers"])
    c = int(w.drivers.corridor[0, 0])
    o = w.cor.off[c]
    road = Event(
        "road_jam",
        T0,
        T0 + timedelta(hours=2),
        planned=False,
        lat=float(w.cor.lat[o]),
        lon=float(w.cor.lon[o]),
        radius_km=0.3,
        magnitude=0.5,
    )
    aff2 = w.add_event(road)
    assert c in aff2["corridors"] and 0 in aff2["drivers"]
    _run(w, 1)
    assert (w.speed_factor[aff2["drivers"]] == 0.5).all()


def test_shop_reports_only_own_station():
    w = _world(story=False)
    with pytest.raises(PermissionError):
        w.shops.report(1, 2, "no_stock", "t")
    w.shops.report(2, 2, "no_stock", "t")


def test_story_parquet_roundtrip(tmp_path: Path):
    from bg.sim.v2.story import read_story

    w = _run(_world(), 14)
    p = w.story.write(tmp_path / "story.parquet")
    drv = w.driver_ids[int(np.nonzero(w.drivers.packs == 2)[0][0])]
    rows = read_story(p, drv)
    assert rows and all(r["bot_id"] == drv for r in rows)
    assert all(r["reason"] for r in rows)


def test_sim_story_route_is_sim_only():
    from bg.api.v1.sim_story import router

    assert router.tags == ["sim_only"]
    assert any(r.path == "/v1/sim/bots/{bot_id}/story" for r in router.routes)


def test_source_urls_are_verified():
    root = project_root() / "config"
    ok = {
        ln.strip()
        for ln in (root / "verified_sources.txt").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.startswith("#")
    }
    raw = yaml.safe_load((root / "sources.yaml").read_text(encoding="utf-8"))
    bad = [
        f"{g}.{k}: {e['source_url']}"
        for g, items in raw.items()
        for k, e in items.items()
        if e.get("source_url") and e["source_url"] not in ok
    ]
    assert not bad, bad


def test_queue_priority_and_chaos_same_for_every_policy():
    """ADR 017: the counter serves in turn, a booked driver goes first; chaos events come
    from their own stream, so baseline and Guardian see the same days."""
    from bg.sim.policies.scheduler import OvernightScheduler
    from bg.sim.v2.world import WorldV2

    w = _world(n=300, story=False)
    rp = w.ripple
    s = 0
    rp.free_at[s][:] = 0.0
    assert rp.serve(s, 100.0, 1, False) == 0.0
    assert rp.serve(s, 100.0, 1, False) > 0.0 or rp.staff[s] > 1
    assert rp.serve(s, 100.0, 1, True) == 0.0
    cfg, p = load_sim_config(), load_params()
    w2 = WorldV2("gurugram", cfg, p, OvernightScheduler(p), T0, 300, 7, story=False)
    for day in range(12):
        w.ripple._chaos(w, day)
        w2.ripple._chaos(w2, day)
    k1 = [(e.kind, e.start, e.station) for e in w.events]
    k2 = [(e.kind, e.start, e.station) for e in w2.events]
    assert k1 == k2 and len(k1) >= 2
