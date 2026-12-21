"""Save and restore a whole simulator state (Session 12, Part A: snapshot-and-branch).

The world object graph is pickled as one unit, so everything it holds comes along: every
RNG stream (CRN generators included), queues and inventories, packs' charge, temperature
and wear, drivers' memory and trust, the policy (Guardian's observation history and its
forecaster) and the nudge engine. The v4 calibration overlay (module-level in
`bg.sim.v2.sources`) is saved next to it and put back on restore.

    snapshot(world, path, extra={"cfg": cfg})
    world, extra = restore(path)

A restored world, stepped N more ticks, matches the uninterrupted run bit for bit
(tests/test_snapshot.py). Evaluation probes that monkeypatch classes are not saved.
"""

from __future__ import annotations

import pickle
from pathlib import Path
from typing import Any

from bg.sim.v2 import sources

FORMAT = 1


def snapshot(world: Any, path: str | Path, extra: dict[str, Any] | None = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = {
        "format": FORMAT,
        "world": world,
        "overrides": dict(sources._OVERRIDE),
        "extra": extra or {},
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("wb") as f:
        pickle.dump(blob, f, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.replace(path)
    return path


def restore(path: str | Path) -> tuple[Any, dict[str, Any]]:
    """Only load snapshots this project wrote (pickle runs code from the file)."""
    with Path(path).open("rb") as f:
        blob = pickle.load(f)  # noqa: S301
    if blob.get("format") != FORMAT:
        raise ValueError(f"snapshot format {blob.get('format')} != {FORMAT}")
    sources._OVERRIDE.clear()
    sources._OVERRIDE.update(blob["overrides"])
    return blob["world"], blob["extra"]
