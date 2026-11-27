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


class HourlyAirSeries(BaseModel):
    """Hourly CAMS series for one city (modelled data — see adapter note)."""

    city: str
    times: list[datetime]
    pm2_5_ugm3: list[float | None] = Field(default_factory=list)
    pm10_ugm3: list[float | None] = Field(default_factory=list)
    no2_ugm3: list[float | None] = Field(default_factory=list)
    so2_ugm3: list[float | None] = Field(default_factory=list)
    dust_ugm3: list[float | None] = Field(default_factory=list)
    us_aqi: list[float | None] = Field(default_factory=list)
    source: str = "open-meteo-cams"
    raw_ref: str | None = None


class HourlyWeatherSeries(BaseModel):
    city: str
    times: list[datetime]
    temperature_c: list[float | None] = Field(default_factory=list)
    wind_speed_kmh: list[float | None] = Field(default_factory=list)
    wind_direction_deg: list[float | None] = Field(default_factory=list)
    boundary_layer_height_m: list[float | None] = Field(default_factory=list)
    source: str = "open-meteo"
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
    score: float = 0.0  # deterministic blend: signal evidence dominates, prior informs
    evidence: list[EvidenceItem] = Field(default_factory=list)
    counter_evidence: list[str] = Field(default_factory=list)


class CheckStatus(str, Enum):
    SUPPORTED = "supported"
    NOT_SUPPORTED = "not_supported"
    NO_DATA = "no_data"


class SignalResult(BaseModel):
    """One deterministic per-cause signal check.

    `strength` is meaningful only when status is SUPPORTED / NOT_SUPPORTED.
    NO_DATA always carries strength 0.0 and a `limitation` explaining what
    feed would be needed — the engine never guesses past a missing feed.
    """

    cause: Cause
    check: str  # deterministic check name
    status: CheckStatus
    strength: float = Field(default=0.0, ge=0.0, le=1.0)
    finding: str  # what the data showed, in plain language
    limitation: str | None = None  # what this feed cannot show
    raw_refs: list[str] = Field(default_factory=list)


class Episode(BaseModel):
    """A detected pollution episode, with the evidence snapshot that fired it."""

    episode_id: str
    detected_at: datetime
    city_cluster: str = "Delhi (CAMS grid)"
    cpcb_aqi_24h: float  # CPCB-style AQI from rolling 24-h PM2.5 mean
    aqi_band: str  # CPCB band name: Good/Satisfactory/Moderate/Poor/Very Poor/Severe
    grap_stage: int | None  # GRAP stage implied by the band (I..IV), None below Poor
    persistence_hours: int  # consecutive hours at/above the Poor threshold
    rate_of_rise_aqi_per_6h: float  # change in rolling AQI over the last 6 hours
    peak_pm2_5_ugm3: float
    current_pm2_5_ugm3: float
    evidence: dict = Field(default_factory=dict)  # values behind the detection
    raw_refs: list[str] = Field(default_factory=list)


class AmplifierAssessment(BaseModel):
    """Weather as amplifier — reported separately, NEVER ranked as a cause."""

    severity: float = Field(ge=0.0, le=1.0)
    factors: list[str] = Field(default_factory=list)  # plain-language factor lines


class AttributionResult(BaseModel):
    episode_id: str
    hypotheses: list[CauseHypothesis]
    margin_note: str  # margin over #2, or an explicit "cannot separate" note
    top_two_separable: bool = True
    signal_results: list[SignalResult] = Field(default_factory=list)
    amplifier: AmplifierAssessment | None = None
    weather_amplifiers: list[str] = Field(default_factory=list)
