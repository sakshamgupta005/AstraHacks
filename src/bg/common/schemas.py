"""Data contracts (v1). Human-readable version: docs/data-contracts.md.

Sign convention: `current_a` is positive when discharging (on the road) and negative
when charging.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = 1

TOPIC_TELEMETRY = "telemetry.v1"
TOPIC_SWAPS = "swaps.v1"
TOPIC_CHARGE_SESSIONS = "charge_sessions.v1"


class BatteryState(StrEnum):
    ON_VEHICLE = "ON_VEHICLE"
    ON_SHELF = "ON_SHELF"
    CHARGING = "CHARGING"
    COOLING = "COOLING"
    FAULT = "FAULT"
    RETIRED = "RETIRED"  # pulled for service / end of life; sends one last reading


# Integer codes used inside the simulator's numpy arrays.
STATE_CODES: tuple[BatteryState, ...] = tuple(BatteryState)
AT_STATION_STATES = frozenset({BatteryState.ON_SHELF, BatteryState.CHARGING, BatteryState.COOLING})


class Segment(StrEnum):
    E_RICKSHAW = "E_RICKSHAW"
    DELIVERY_2W = "DELIVERY_2W"


class _Msg(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1] = SCHEMA_VERSION


class BatteryTelemetry(_Msg):
    battery_id: str
    ts: AwareDatetime
    soc_pct: float = Field(ge=0, le=100)
    voltage_v: float = Field(ge=0)
    current_a: float  # + discharge, - charge
    temp_c: float = Field(ge=-40, le=120)
    bms_soh_pct: float = Field(ge=0, le=100)
    cycle_count: int = Field(ge=0)
    state: BatteryState
    station_id: str | None = None
    vehicle_id: str | None = None
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    odometer_km: float | None = Field(default=None, ge=0)  # vehicle odometer, on a vehicle only
    chemistry: str = "LFP"
    nominal_kwh: float = Field(gt=0)

    @model_validator(mode="after")
    def _location_rules(self) -> BatteryTelemetry:
        if (self.lat is None) != (self.lon is None):
            raise ValueError("lat and lon must both be set or both be absent")
        if self.lat is not None and self.state != BatteryState.ON_VEHICLE:
            raise ValueError("lat/lon are only reported when the battery is on a vehicle")
        if self.odometer_km is not None and self.state != BatteryState.ON_VEHICLE:
            raise ValueError("odometer_km is only reported when the battery is on a vehicle")
        if self.station_id is not None and self.vehicle_id is not None:
            raise ValueError("a battery can't be at a station and on a vehicle at once")
        return self


class SwapEvent(_Msg):
    swap_id: str
    ts: AwareDatetime
    station_id: str
    driver_id: str
    battery_in_id: str  # returned by the driver
    soc_in: float = Field(ge=0, le=100)
    temp_in: float
    battery_out_id: str  # handed to the driver
    soc_out: float = Field(ge=0, le=100)


class ChargeSession(_Msg):
    session_id: str
    battery_id: str
    station_id: str
    charger_id: str
    start_ts: AwareDatetime
    end_ts: AwareDatetime
    start_soc: float = Field(ge=0, le=100)
    end_soc: float = Field(ge=0, le=100)
    start_temp_c: float
    max_temp_c: float
    energy_kwh: float = Field(ge=0)
    avg_c_rate: float = Field(ge=0)

    @model_validator(mode="after")
    def _ordering(self) -> ChargeSession:
        if self.end_ts < self.start_ts:
            raise ValueError("end_ts must be >= start_ts")
        if self.max_temp_c < self.start_temp_c:
            raise ValueError("max_temp_c must be >= start_temp_c")
        return self


# ---- static entities (DB rows, not stream messages) ----


class Station(BaseModel):
    model_config = ConfigDict(extra="forbid")
    station_id: str
    lat: float
    lon: float
    zone: str
    n_chargers: int = Field(ge=0)
    n_slots: int = Field(ge=0)
    partner_id: str
    shelf_temp_offset_c: float


class Driver(BaseModel):
    model_config = ConfigDict(extra="forbid")
    driver_id: str
    segment: Segment
    home_station_id: str
    shift_start_hour: float = Field(ge=0, lt=24)
    shift_end_hour: float = Field(ge=0, lt=24)
    typical_daily_km: float = Field(ge=0)
    swap_threshold_soc: float = Field(ge=0, le=100)
    load_factor: float = Field(gt=0)


class Battery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    battery_id: str
    chemistry: str
    nominal_kwh: float = Field(gt=0)
    commissioned_at: datetime
    initial_soh_pct: float = Field(ge=0, le=100)
