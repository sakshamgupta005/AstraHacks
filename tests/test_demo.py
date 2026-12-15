"""Twin demo: deterministic recording, loop wraps day 3 -> 1, playback works offline."""

from __future__ import annotations

import copy

from fastapi import FastAPI
from fastapi.testclient import TestClient

from bg.api.v1 import demo
from bg.demo.record import load_scenario, record_side


def _tiny():
    sc = load_scenario()
    sc = copy.deepcopy(sc) | {"warmup_days": 1, "demo_days": 3, "frame_min": 60}
    return sc


def test_recording_is_deterministic():
    sc = _tiny()
    a = record_side("guardian", sc, 500)
    b = record_side("guardian", copy.deepcopy(sc), 500)
    assert [d["end"] for d in a["days"]] == [d["end"] for d in b["days"]]
    assert [f["c"] for f in a["days"][1]["frames"]] == [f["c"] for f in b["days"][1]["frames"]]
    assert a["notifications"] == b["notifications"]


def _client(monkeypatch) -> TestClient:
    monkeypatch.setattr(
        demo, "schedule", lambda: {"recording": "mini", "loop_seconds_per_day": 240}
    )
    demo.recording.cache_clear()
    app = FastAPI()  # no lifespan: no database, no Redis
    app.include_router(demo.router)
    app.include_router(demo.notif_router)
    return TestClient(app)


def test_loop_wraps_from_day_3_to_day_1(monkeypatch):
    c = _client(monkeypatch)
    n = demo._n_days()
    assert n == 3
    for pos, day in ((3 * 240 - 0.5, 3), (3 * 240 + 0.5, 1), (240 + 1, 2)):
        monkeypatch.setattr(demo.time, "time", lambda p=pos: demo._loop_epoch + p)
        f = c.get("/v1/demo/frame", params={"mode": "loop"}).json()
        assert f["day"] == day
    monkeypatch.setattr(demo.time, "time", lambda: demo._loop_epoch + 3 * 240 - 0.5)
    last = c.get("/v1/demo/frame", params={"mode": "loop"}).json()
    assert last["frame"] == last["frames_in_day"] - 1


def test_playback_works_offline(monkeypatch):
    c = _client(monkeypatch)
    f = c.get("/v1/demo/frame", params={"mode": "explore", "day": 2, "t": "10:00"}).json()
    assert f["t"] >= "10:00" and set(f["counters"]) == {"baseline", "guardian", "delta"}
    assert c.post("/v1/demo/reset").json()["step"] == 0
    d = c.get("/v1/demo/frame", params={"mode": "director", "day": 1}).json()
    assert "{" not in d["callout"] and d["step"] == 1
    assert c.post("/v1/demo/next").json()["step"] == 1
    days = c.get("/v1/demo/days").json()
    assert len(days["guardian"]) == 3 and "this_day" in days["guardian"][1]
    story = c.get("/v1/demo/warmup-story").json()
    assert story["learning_curve"] and story["hand_off"]
    st = story["day_2_vs_last"]["station_id"]
    assert c.get("/v1/demo/learning", params={"station": st}).json()["mae_by_day"]
