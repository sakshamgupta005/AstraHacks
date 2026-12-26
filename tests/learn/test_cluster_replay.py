import json
from dataclasses import asdict

from scripts.learn.cluster_replay import replay

from bg.brain.mpc.model import StationState
from bg.learn.cluster_plan import ClusterStation


def test_replay_passes_fitted_probabilities_into_the_joint_plan(tmp_path):
    rows = []
    for driver in range(12):
        for i, accepted in enumerate((False, True)):
            rows.append(
                {
                    "kind": "lookahead",
                    "t": i,
                    "driver": driver,
                    "hour": 10.0,
                    "segment": 0,
                    "eta_h": 1.0,
                    "distance_km": 1.0,
                    "coins": 50 + 100 * i,
                    "accepted": accepted,
                    "follow_through": {"status": "swap_at_target" if accepted else "declined"},
                }
            )
    (tmp_path / "offers.jsonl").write_text("\n".join(map(json.dumps, rows)))
    stations = [
        asdict(ClusterStation(i, StationState(0, ready, [], [], [], 1), (need,), (0,), 0.1))
        for i, ready, need in ((0, 0, 2), (1, 2, 0), (2, 2, 0))
    ]
    redirects = [
        {
            "driver": 100,
            "origin": 0,
            "destination": i,
            "source_slot": 0,
            "packs": 2,
            "expected_cost_rupees": 0.0,
            "features": {
                "distance_km": 1.0,
                "coins": coins,
                "hour": 10.0,
                "eta_h": 1.0,
                "segment": 0,
                "previous_offers": 0,
                "previous_accepts": 0,
            },
        }
        for i, coins in ((1, 50), (2, 150))
    ]

    result = replay(
        {"stations": stations, "redirects": redirects, "stockout_rupees": 60}, [tmp_path]
    )

    low, high = result["candidate_probabilities"]
    assert low["follow_through"] < high["follow_through"]
    assert result["joint"]["redirects_now"] == (high,)
    assert result["charge_only"]["expected_unserved_packs"] == 2
    assert result["joint"]["expected_unserved_packs"] < 2
