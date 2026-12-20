"""Experiment boundaries shared by the collector and offline stages."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    seed: int
    packs: int = 8000
    drivers: int = 1852
    stations: int = 44
    size: int = 3
    hours: int = 24

    def __post_init__(self):
        if self.packs < 8000 or not 0 < self.drivers < self.packs or self.stations < self.size:
            raise ValueError("invalid fleet or inventory below the learning reference")
        if self.size not in range(3, 6) or self.hours not in (24, 48):
            raise ValueError("expected 3–5 stations and 24 or 48 hours")
        if not (100 <= self.seed <= 999 or 50000 <= self.seed <= 50099):
            raise ValueError(
                "Only development and validation seeds allowed. Test 60000–69999 reserved."
            )

    @property
    def split(self):
        return "development" if self.seed < 1000 else "validation"

    @property
    def key(self):
        return (
            f"{self.packs}-{self.drivers}-{self.stations}-{self.size}-{self.hours}/seed={self.seed}"
        )
