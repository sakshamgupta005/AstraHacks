import json
import sys

import pytest
from scripts.learn.shop_pool import main, shop_pool


@pytest.fixture
def pair():
    base = dict(
        world_version="v4",
        city="delhi",
        seed=101,
        start="fixture",
        days=2,
        drivers=20,
        stations=3,
        station_nearest_km=[1, 2, 1],
        v2={"visits": 20},
        batteries=40,
        crn=True,
        policy="baseline",
        shop_visits_daily=[[4, 5, 0], [6, 5, 0]],
    )
    policy = dict(
        base, v2={"visits": 24}, policy="scheduler", shop_visits_daily=[[1, 4, 2], [7, 8, 2]]
    )
    return base, policy


def test_shop_losses_settle_over_the_run_before_pooling(pair):
    report = shop_pool(*pair, share=10, savings={"low": -5, "mid": 15, "high": 30})
    assert report["payment_by_shop_index_rupees"] == {0: 20}
    assert report["pool_rupees"] == 20
    assert report["shops_without_baseline_visits"] == 1
    assert report["income_change_pct_active_shops"] == {"worst": -20, "p10": -16, "median": 0}
    assert report["budget"]["low"]["unfunded_rupees"] == 20
    assert report["budget"]["mid"]["unfunded_rupees"] == 5
    assert report["budget"]["high"]["net_after_pool_rupees"] == 10


@pytest.mark.parametrize(
    "change",
    [
        {"seed": 102},
        {"station_nearest_km": [2, 1, 1]},
        {"v2": {"visits": 0}},
        {"crn": False},
        {"shop_visits_daily": [[-1, 2, 3]]},
        {"shop_visits_daily": [[1, 2]]},
    ],
)
def test_bad_pairs_are_refused(pair, change):
    base, policy = pair
    with pytest.raises(ValueError):
        shop_pool(base, policy | change, share=10, savings={})


def test_command_reads_the_configured_operator_share(pair, tmp_path, capsys, monkeypatch):
    files = []
    for run in pair:
        path = tmp_path / (run["policy"] + ".json")
        path.write_text(json.dumps(run), encoding="utf-8")
        files.append(str(path))
    monkeypatch.setattr(sys, "argv", ["shop_pool", *files, "--net-rupees", "0", "100", "200"])
    main()
    report = json.loads(capsys.readouterr().out)
    assert report["pool_rupees"] == 2 * report["rupees_per_visit_assumption"]
