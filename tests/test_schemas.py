from __future__ import annotations

import orjson
import pytest
from pydantic import ValidationError

from bg.common.schemas import BatteryState, BatteryTelemetry, ChargeSession, SwapEvent

BASE = {
    "schema_version": 1,
    "battery_id": "BAT000001",
    "ts": "2026-12-13T10:00:00Z",
    "soc_pct": 55.5,
    "voltage_v": 52.1,
    "current_a": 12.0,
    "temp_c": 31.2,
    "bms_soh_pct": 96.1,
    "cycle_count": 410,
    "state": "ON_VEHICLE",
    "vehicle_id": "VEH000001",
    "lat": 28.6,
    "lon": 77.2,
    "chemistry": "LFP",
    "nominal_kwh": 2.56,
}


def test_telemetry_roundtrip_json():
    t = BatteryTelemetry.model_validate_json(orjson.dumps(BASE))
    assert t.state is BatteryState.ON_VEHICLE
    assert t.ts.utcoffset().total_seconds() == 0
    again = BatteryTelemetry.model_validate_json(t.model_dump_json())
    assert again == t


@pytest.mark.parametrize(
    "patch",
    [
        {"soc_pct": 101},
        {"soc_pct": -0.1},
        {"schema_version": 2},
        {"state": "FLYING"},
        {"ts": "2026-12-13T10:00:00"},  # naive timestamps are rejected
        {"unknown_field": 1},
        {"lat": None},  # lat without lon
        {"station_id": "STN0001"},  # station and vehicle at once
    ],
)
def test_telemetry_rejects_bad_input(patch):
    with pytest.raises(ValidationError):
        BatteryTelemetry.model_validate({**BASE, **patch})


def test_location_only_on_vehicle():
    shelf = {**BASE, "state": "ON_SHELF", "vehicle_id": None, "station_id": "STN0001"}
    with pytest.raises(ValidationError):
        BatteryTelemetry.model_validate(shelf)
    ok = {**shelf, "lat": None, "lon": None}
    assert BatteryTelemetry.model_validate(ok).station_id == "STN0001"


def test_swap_event():
    s = SwapEvent.model_validate(
        {
            "swap_id": "SWP-1",
            "ts": "2026-12-13T10:00:00+05:30",
            "station_id": "STN0001",
            "driver_id": "DRV000001",
            "battery_in_id": "BAT000001",
            "soc_in": 18.0,
            "temp_in": 38.0,
            "battery_out_id": "BAT000002",
            "soc_out": 99.0,
        }
    )
    assert s.schema_version == 1


def test_charge_session_ordering():
    good = {
        "session_id": "CHG-1",
        "battery_id": "BAT000001",
        "station_id": "STN0001",
        "charger_id": "STN0001-C00",
        "start_ts": "2026-12-13T10:00:00Z",
        "end_ts": "2026-12-13T12:00:00Z",
        "start_soc": 20,
        "end_soc": 100,
        "start_temp_c": 35,
        "max_temp_c": 41,
        "energy_kwh": 2.0,
        "avg_c_rate": 0.4,
    }
    ChargeSession.model_validate(good)
    with pytest.raises(ValidationError):
        ChargeSession.model_validate({**good, "end_ts": "2026-12-13T09:00:00Z"})
    with pytest.raises(ValidationError):
        ChargeSession.model_validate({**good, "max_temp_c": 30})
