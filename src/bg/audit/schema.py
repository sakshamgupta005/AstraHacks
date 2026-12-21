"""Input records for the read-only station audit."""

from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[str, Field(min_length=1, max_length=128)]
Percent = Annotated[float, Field(ge=0, le=100)]


class AuditRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class PackSample(AuditRecord):
    at: AwareDatetime
    pack_id: Identifier
    soc_pct: Percent
    on_site: bool


class ReadySample(AuditRecord):
    at: AwareDatetime
    packs: Annotated[int, Field(ge=0)]


class ChargeSession(AuditRecord):
    pack_id: Identifier
    start: AwareDatetime
    end: AwareDatetime
    start_soc_pct: Percent
    end_soc_pct: Percent
    temp_c: Annotated[float, Field(gt=-273.15)]
    age_days: Annotated[float, Field(ge=0)]

    @model_validator(mode="after")
    def validate_order(self):
        if self.end <= self.start or self.end_soc_pct < self.start_soc_pct:
            raise ValueError("Charge sessions need ordered times and nondecreasing charge.")
        return self


class Handout(AuditRecord):
    at: AwareDatetime
    pack_id: Identifier


class AuditLog(AuditRecord):
    """Observed station records covering one explicitly bounded interval."""

    station_id: Identifier
    started_at: AwareDatetime
    ended_at: AwareDatetime
    chargers: Annotated[int, Field(gt=0)]
    samples: list[PackSample]
    ready: list[ReadySample]
    charges: list[ChargeSession]
    handouts: list[Handout]

    @model_validator(mode="after")
    def validate_window(self):
        if self.ended_at <= self.started_at:
            raise ValueError("The observation window must end after it starts.")
        for group in (self.samples, self.ready, self.handouts):
            if any(not self.started_at <= item.at <= self.ended_at for item in group):
                raise ValueError("Observation timestamps must lie within the declared window.")
        if any(
            not self.started_at <= item.start < item.end <= self.ended_at for item in self.charges
        ):
            raise ValueError("Charge session times must lie within the declared window.")
        return self
