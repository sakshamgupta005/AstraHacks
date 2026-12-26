import json
from datetime import UTC, datetime

import numpy as np
from scripts.learn.forecast_backtest import load_pack_counts


def test_load_pack_counts_uses_complete_local_hours_and_counts_both_packs(tmp_path):
    (tmp_path / "meta.json").write_text(json.dumps({"stations": 3, "days": 0.125}))
    # 05:30 through 08:30 local. Only 06:00 and 07:00 are fully observed.
    np.savez_compressed(
        tmp_path / "bots.npz",
        start=datetime(2027, 2, 1, tzinfo=UTC).timestamp(),
        tz_s=19800.0,
        visits=np.array(
            [
                [0, 0, 1, 20, 2, 0],
                [1800, 1, 0, 30, 2, 0],
                [2100, 2, 0, 25, 1, 1],
                [5400, 0, 1, 10, 2, 0],
                [9000, 1, 1, 30, 2, 0],
            ]
        ),
    )

    counts, first_hour = load_pack_counts(tmp_path)

    assert first_hour == datetime(2027, 2, 1, 6)
    np.testing.assert_array_equal(counts, [[3, 0], [0, 2], [0, 0]])
