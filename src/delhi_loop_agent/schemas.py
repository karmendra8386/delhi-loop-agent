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
    # Added Phase 5: a deweathering feature (Grange & Carslaw use RH).
    # Series persisted before this field existed simply carry it empty;
    # the deweathering fit excludes the feature then and says so.
    relative_humidity_pct: list[float | None] = Field(default_factory=list)
    source: str = "open-meteo"
    raw_ref: str | None = None


class FireSummary(BaseModel):
    region: str
    window_start: datetime
    window_end: datetime
    detection_count: int
    # Rows present in the CSV that could not be parsed as detections
    # (unparseable coordinates). Counted and reported, never silently
    # dropped; defaults keep pre-v2 records valid.
    invalid_rows: int = 0
    validation_note: str | None = None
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


# ---------------------------------------------------------------------------
# Phase 4 — strategic plan + approval gate schemas.
#
# A plan is a versioned document object. It is DRAFTED deterministically
# from an AttributionResult; it becomes "issued" only when a human decision
# is recorded through the approval gate. The agent itself issues nothing.
# ---------------------------------------------------------------------------


class MeasureStatus(str, Enum):
    """Per-measure lifecycle (his IDO vocabulary): a measure is only KEPT
    after measured validation in Phase 5 — approval alone never promotes."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    IN_FORCE = "in_force"
    MEASURED = "measured"
    KEPT = "kept"
    ADJUSTED = "adjusted"
    DROPPED = "dropped"


class PlanMeasure(BaseModel):
    control_id: str
    cause: Cause | None = None  # None for amplifier-response steps
    action: str
    owner: str  # the agency that could actually do it
    horizon: str  # "A" = stop this episode worsening; "B" = shrink the next one
    grap_anchor: str
    basis_type: str  # measured_precedent | unproven | preparedness
    expected_effect_basis: str  # citation, or an explicit honesty label
    sequence: int = 1
    status: MeasureStatus = MeasureStatus.PROPOSED


class PlanStatus(str, Enum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"


class DecisionRecord(BaseModel):
    plan_id: str
    decision: str  # "approved" | "rejected"
    decided_by: str
    decided_at: datetime
    reason: str | None = None  # mandatory for rejection (enforced by the gate)
    plan_hash: str  # SHA-256 of the plan content as decided — must match


class StrategicPlan(BaseModel):
    plan_id: str
    episode_id: str
    version: int = 1
    status: PlanStatus = PlanStatus.DRAFT
    created_at: datetime
    # Stage-recommendation package: measured trigger + current readings
    recommended_grap_stage: int | None
    trigger_summary: str
    current_readings: dict = Field(default_factory=dict)
    forecast_line: str
    evidence_pack_ref: str | None = None  # run file the attribution came from
    # Ranked causes with margins (the attribution, carried into the package)
    ranked_causes: list[CauseHypothesis] = Field(default_factory=list)
    margin_note: str = ""
    open_caveats: list[str] = Field(default_factory=list)  # unassessed causes etc.
    amplifier_note: str | None = None
    # The two horizons
    horizon_a: list[PlanMeasure] = Field(default_factory=list)
    horizon_b: list[PlanMeasure] = Field(default_factory=list)
    amplifier_response: list[PlanMeasure] = Field(default_factory=list)
    ceiling_statement: str | None = None  # regional-inflow ceiling, when applicable
    monitoring_commitment: str = ""
    narrative: str | None = None  # OPTIONAL model polish; never load-bearing
    narrative_source: str | None = None
    decision: DecisionRecord | None = None
    plan_hash: str = ""  # SHA-256 over the plan's substantive content


# ---------------------------------------------------------------------------
# Phase 5 — impact monitoring schemas.
#
# The monitor is where approval stops and evidence starts: a plan's
# measures move APPROVED -> IN_FORCE -> MEASURED -> KEPT/ADJUSTED/DROPPED,
# and the MEASURED step is impossible without a stored deweathered
# comparison that carries its window reference. The comparison ALWAYS
# carries the raw delta beside the deweathered delta — the weather's
# share of any change is shown, never hidden inside a single number.
# ---------------------------------------------------------------------------


class DeweatherComparison(BaseModel):
    """Weather-normalised before/after comparison for one city series.

    raw_delta and deweathered_delta are a pair: both are always present,
    both are always reported. weather_effect is the part of the raw
    change the fitted weather model attributes to meteorology.
    """

    city: str = "Delhi"
    baseline_window: dict  # {"start": iso, "end": iso} — the window reference
    period_window: dict  # {"start": iso, "end": iso}
    n_baseline_hours: int
    n_period_hours: int
    baseline_observed_mean_pm2_5: float
    period_observed_mean_pm2_5: float
    baseline_predicted_mean_pm2_5: float  # model on baseline weather
    period_predicted_mean_pm2_5: float  # model on period weather
    weather_effect_pm2_5: float  # period_predicted - baseline_predicted
    raw_delta_pm2_5: float  # period_observed - baseline_observed
    deweathered_delta_pm2_5: float  # raw_delta - weather_effect
    deweathered_period_mean_pm2_5: float  # period_observed - weather_effect
    model_r_squared: float  # fit quality on the baseline window
    features_used: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    raw_refs: list[str] = Field(default_factory=list)
    # Claim discipline (v2): a deweathered comparison measures the
    # AGGREGATE change across the whole city grid between two windows.
    # That is a different claim from "measure X worked", which requires
    # measure-linked evidence (readings at the measure's own locations
    # and times). The comparison states its own scope in these fields
    # so no downstream text can quietly upgrade it.
    claim_scope: str = "aggregate_only"
    aggregate_change_statement: str = ""
    measure_attribution: str = "not_established"
    measure_attribution_note: str = (
        "This comparison measures the aggregate, weather-normalised "
        "change in Delhi-wide PM2.5 between the baseline and period "
        "windows. An aggregate change is NOT evidence that any "
        "individual measure in the plan caused it: no measure-linked "
        "evidence (readings at the measure's locations and times, "
        "against a comparison the measure could not have affected) is "
        "attached to this comparison."
    )


class MonitorState(str, Enum):
    """Plan-level monitoring lifecycle. KEPT/ADJUSTED/DROPPED are verdicts
    and are reachable ONLY from MEASURED."""

    APPROVED = "approved"
    IN_FORCE = "in_force"
    MEASURED = "measured"
    KEPT = "kept"
    ADJUSTED = "adjusted"
    DROPPED = "dropped"


class MonitorRecord(BaseModel):
    plan_id: str
    episode_id: str
    state: MonitorState = MonitorState.APPROVED
    registered_at: datetime
    updated_at: datetime
    started_by: str | None = None  # who put the measures in force
    comparison: DeweatherComparison | None = None  # required before any verdict
    verdict: str | None = None  # kept | adjusted | dropped
    verdict_by: str | None = None
    verdict_reason: str | None = None
    # What kind of evidence the verdict rests on (v2 claim discipline):
    # "aggregate_only" — the city-wide deweathered delta plus the
    # human's stated reason; "aggregate_plus_measure_linked" — the
    # human additionally attached measure-linked evidence (readings at
    # the measures' locations/times). The record never lets an
    # aggregate delta masquerade as per-measure proof.
    evidence_scope: str = "aggregate_only"
    measure_evidence: list[str] = Field(default_factory=list)


class EpisodeAccount(BaseModel):
    """Per-episode accounting: how long, how bad, and — when a deweathering
    model is supplied — how long the episode would have lasted under
    baseline-typical weather (the deweathered expectation)."""

    episode_id: str
    start: datetime  # first hour the detection rule fired
    end: datetime  # last hour the detection rule fired
    duration_hours: float
    episode_days: float
    peak_aqi: float
    peak_pm2_5_ugm3: float
    expected_duration_hours: float | None = None
    duration_vs_expected_hours: float | None = None  # observed - expected
    note: str | None = None
