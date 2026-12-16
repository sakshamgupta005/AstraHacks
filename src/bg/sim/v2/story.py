"""Per-bot story log: append-only events with reasons, written as Parquet (sim only)."""

from __future__ import annotations

from pathlib import Path

COLUMNS = ("day", "ts", "bot", "bot_id", "event", "reason", "station", "soc", "value")


class Story:
    def __init__(self) -> None:
        self.rows: list[tuple] = []

    def add(
        self,
        day: str,
        ts: str,
        bot: str,
        bot_id: str,
        event: str,
        reason: str,
        station: str = "",
        soc: float = float("nan"),
        value: float = float("nan"),
    ) -> None:
        self.rows.append((day, ts, bot, bot_id, event, reason, station, soc, value))

    def write(self, path: Path) -> Path:
        import pyarrow as pa
        import pyarrow.parquet as pq

        cols = list(zip(*self.rows, strict=True)) if self.rows else [[] for _ in COLUMNS]
        table = pa.table({c: list(v) for c, v in zip(COLUMNS, cols, strict=True)})
        path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(table, path, compression="zstd")
        return path


def read_story(path: Path, bot_id: str, day: str | None = None) -> list[dict]:
    import pyarrow.parquet as pq

    flt = [("bot_id", "=", bot_id)] + ([("day", "=", day)] if day else [])
    t = pq.read_table(path, filters=flt)
    t = t.sort_by([("ts", "ascending")]) if t.num_rows else t
    return t.to_pylist()
