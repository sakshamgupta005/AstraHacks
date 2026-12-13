"""Deterministic, human-readable IDs. Index-based so the same seed gives the same IDs."""


def battery_id(i: int) -> str:
    return f"BAT{i:06d}"


def driver_id(i: int) -> str:
    return f"DRV{i:06d}"


def vehicle_id(i: int) -> str:
    return f"VEH{i:06d}"


def station_id(i: int) -> str:
    return f"STN{i:04d}"


def partner_id(i: int) -> str:
    return f"PTN{i:04d}"


def charger_id(station_idx: int, j: int) -> str:
    return f"{station_id(station_idx)}-C{j:02d}"


def run_key(seed: int, start_epoch_s: int) -> str:
    """Identifies one simulator run: same seed + same start => same IDs (idempotent replays);
    a different start (e.g. another realtime run) never collides."""
    return f"{seed}-{start_epoch_s}"


def swap_id(run: str, n: int) -> str:
    return f"SWP-{run}-{n:010d}"


def session_id(run: str, n: int) -> str:
    return f"CHG-{run}-{n:010d}"
