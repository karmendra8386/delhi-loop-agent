"""Pydantic schemas for every stage's input/output.

Design rules from the blueprint:
  * Weather is an amplifier, never a cause.
  * Attribution output is a ranked hypothesis set — never a fake-precise
    percentage split.
  * Every number the agent states must trace to a raw feed payload persisted
    under data/ (provenance via `source` + `raw_ref`).
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class City(BaseModel):
    name: str
    latitude: float
    longitude: float


# Delhi + the four NCR cities verified live against CAMS on 2026-11-22.
NCR_CITIES: list[City] = [
    City(name="Delhi", latitude=28.6139, longitude=77.2090),
    City(name="Gurugram", latitude=28.4595, longitude=77.0266),
    City(name="Noida", latitude=28.5355, longitude=77.3910),
    City(name="Ghaziabad", latitude=28.6692, longitude=77.4538),
    City(name="Faridabad", latitude=28.4089, longitude=77.3178),
]


class WeatherSnapshot(BaseModel):
    city: str
    observed_at: datetime
    temperature_c: float | None = None
    wind_speed_kmh: float | None = None
    wind_direction_deg: float | None = None
    boundary_layer_height_m: float | None = None
    precipitation_mm: float | None = None
    source: str = "open-meteo"
    raw_ref: str | None = None  # path of persisted raw payload


class AirQualitySnapshot(BaseModel):
    city: str
    observed_at: datetime
    pm2_5_ugm3: float | None = None
    pm10_ugm3: float | None = None
    dust_ugm3: float | None = None
    us_aqi: float | None = None
    source: str = "open-meteo-cams"
    raw_ref: str | None = None


class StationReading(BaseModel):
    station: str
    city: str
    observed_at: datetime
    pm2_5_ugm3: float | None = None
    pm10_ugm3: float | None = None
    no2_ugm3: float | None = None
    so2_ugm3: float | None = None
    source: str  # openaq | waqi
    raw_ref: str | None = None


class FireSummary(BaseModel):
    region: str
    window_start: datetime
    window_end: datetime
    detection_count: int
    source: str = "nasa-firms"
    raw_ref: str | None = None


class Cause(str, Enum):
    STUBBLE_BURNING = "stubble_burning"
    TRAFFIC = "traffic"
    CONSTRUCTION_DUST = "construction_dust"
    INDUSTRY = "industry"
    WASTE_BURNING = "waste_burning"
    DOMESTIC_HEATING = "domestic_heating"
    FIREWORKS = "fireworks"
    REGIONAL_INFLOW = "regional_inflow"


class EvidenceItem(BaseModel):
    cause: Cause
    signal: str  # name of the deterministic check that produced this
    finding: str  # what the data showed, in plain language
    strength: float = Field(ge=0.0, le=1.0)  # deterministic signal strength
    raw_refs: list[str] = Field(default_factory=list)


class CauseHypothesis(BaseModel):
    cause: Cause
    rank: int
    evidence: list[EvidenceItem] = Field(default_factory=list)
    counter_evidence: list[str] = Field(default_factory=list)


class AttributionResult(BaseModel):
    episode_id: str
    hypotheses: list[CauseHypothesis]
    margin_note: str  # margin over #2, or an explicit "cannot separate" note
    weather_amplifiers: list[str] = Field(default_factory=list)
