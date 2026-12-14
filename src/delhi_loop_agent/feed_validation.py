"""Feed validation + sanitisation (v2).

Every parsed series passes through here before the detector, the
signal checks or the deweathering fit may use it. Two separate jobs:

  * VALIDATE — describe the series' integrity: timestamp continuity
    (monotonic order, duplicate stamps, gaps against the expected
    hourly cadence, stamps in the future), non-finite values, and
    physically implausible values. Gaps are FLAGGED in the validation
    record (which lands in the run file's provenance) — never silently
    interpolated; this codebase does not fabricate hours.

  * SANITISE — produce the series the pipeline may actually use:
    duplicate timestamps collapse to their last value, out-of-order
    stamps are sorted back into order, and non-finite / negative /
    implausible values become None (missing) instead of poisoning a
    mean, a fit, or a ranking. Every repair is counted in the
    validation record — sanitising is loud, never silent.

Bounds are Delhi-plausibility bounds, stated here so they can be
argued with: concentrations 0..2000 µg/m³ (severe Delhi episodes peak
near 1000; 2000 leaves headroom while still catching garbage like
99999), US AQI 0..1000, temperature -60..60 °C, wind 0..250 km/h,
direction 0..360°, boundary layer 0..10000 m, humidity 0..100 %.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, Field

from .schemas import HourlyAirSeries, HourlyWeatherSeries

MAX_CONCENTRATION_UGM3 = 2000.0
MAX_US_AQI = 1000.0

_AIR_BOUNDS: dict[str, tuple[float, float]] = {
    "pm2_5_ugm3": (0.0, MAX_CONCENTRATION_UGM3),
    "pm10_ugm3": (0.0, MAX_CONCENTRATION_UGM3),
    "no2_ugm3": (0.0, MAX_CONCENTRATION_UGM3),
    "so2_ugm3": (0.0, MAX_CONCENTRATION_UGM3),
    "dust_ugm3": (0.0, MAX_CONCENTRATION_UGM3),
    "us_aqi": (0.0, MAX_US_AQI),
}

_WX_BOUNDS: dict[str, tuple[float, float]] = {
    "temperature_c": (-60.0, 60.0),
    "wind_speed_kmh": (0.0, 250.0),
    "wind_direction_deg": (0.0, 360.0),
    "boundary_layer_height_m": (0.0, 10000.0),
    "relative_humidity_pct": (0.0, 100.0),
}


class SeriesGap(BaseModel):
    after: datetime  # last stamp before the gap
    before: datetime  # first stamp after the gap
    missing_hours: int


class SeriesValidation(BaseModel):
    """The integrity record for one parsed series. Travels with the run
    file as provenance; `issues` is the human-readable summary."""

    feed: str  # adapter/source name
    subject: str  # city or station the series describes
    n_points: int
    start: datetime | None = None
    end: datetime | None = None
    monotonic: bool = True
    out_of_order_steps: int = 0
    duplicate_timestamps: int = 0
    gaps: list[SeriesGap] = Field(default_factory=list)
    future_timestamps: int = 0
    non_finite_values: int = 0
    out_of_range_values: int = 0
    values_nulled: int = 0  # repairs applied by sanitise_*
    issues: list[str] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues


def _check_times(times: list[datetime], v: SeriesValidation,
                 now: datetime | None) -> None:
    if not times:
        v.issues.append("series is empty")
        return
    v.start, v.end = times[0], times[-1]
    seen: set[datetime] = set()
    for t in times:
        if t in seen:
            v.duplicate_timestamps += 1
        seen.add(t)
    for prev, cur in zip(times, times[1:]):
        if cur < prev:
            v.monotonic = False
            v.out_of_order_steps += 1
        delta = cur - prev
        if delta > timedelta(hours=1):
            missing = int(delta.total_seconds() // 3600) - 1
            if missing > 0:
                v.gaps.append(SeriesGap(after=prev, before=cur,
                                        missing_hours=missing))
    if now is not None:
        v.future_timestamps = sum(1 for t in times if t > now)
    if not v.monotonic:
        v.issues.append(
            f"{v.out_of_order_steps} out-of-order timestamp step(s)")
    if v.duplicate_timestamps:
        v.issues.append(f"{v.duplicate_timestamps} duplicate timestamp(s)")
    if v.gaps:
        total = sum(g.missing_hours for g in v.gaps)
        v.issues.append(
            f"{len(v.gaps)} timestamp gap(s), {total} hour(s) missing "
            "(flagged, never interpolated)")
    if v.future_timestamps:
        v.issues.append(
            f"{v.future_timestamps} timestamp(s) in the future")


def _scan_values(series: BaseModel, bounds: dict[str, tuple[float, float]],
                 v: SeriesValidation) -> None:
    for field_name, (lo, hi) in bounds.items():
        for value in getattr(series, field_name, []) or []:
            if value is None:
                continue
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                v.non_finite_values += 1
            elif value < lo or value > hi:
                v.out_of_range_values += 1
    if v.non_finite_values:
        v.issues.append(
            f"{v.non_finite_values} non-finite value(s) (NaN/Infinity/text)")
    if v.out_of_range_values:
        v.issues.append(
            f"{v.out_of_range_values} physically implausible value(s)")


def _clean_column(values: list, lo: float, hi: float) -> tuple[list, int]:
    cleaned: list = []
    nulled = 0
    for value in values:
        if value is None:
            cleaned.append(None)
        elif not isinstance(value, (int, float)) or not math.isfinite(value) \
                or value < lo or value > hi:
            cleaned.append(None)
            nulled += 1
        else:
            cleaned.append(value)
    return cleaned, nulled


def _dedupe_sorted(times: list[datetime]) -> tuple[list[int], int]:
    """Indices that keep the LAST value per timestamp, in time order."""
    last_index: dict[datetime, int] = {}
    for i, t in enumerate(times):
        last_index[t] = i
    kept = sorted(last_index.values(), key=lambda i: times[i])
    return kept, len(times) - len(kept)


def validate_air_series(series: HourlyAirSeries,
                        now: datetime | None = None) -> SeriesValidation:
    v = SeriesValidation(feed=series.source, subject=series.city,
                         n_points=len(series.times))
    _check_times(series.times, v, now)
    _scan_values(series, _AIR_BOUNDS, v)
    return v


def validate_weather_series(series: HourlyWeatherSeries,
                            now: datetime | None = None) -> SeriesValidation:
    v = SeriesValidation(feed=series.source, subject=series.city,
                         n_points=len(series.times))
    _check_times(series.times, v, now)
    _scan_values(series, _WX_BOUNDS, v)
    return v


def sanitise_air_series(
    series: HourlyAirSeries, now: datetime | None = None
) -> tuple[HourlyAirSeries, SeriesValidation]:
    """(usable series, validation record). The record describes the
    series as RECEIVED; values_nulled counts the repairs applied."""
    v = validate_air_series(series, now=now)
    kept, dropped = _dedupe_sorted(series.times)
    updates: dict = {"times": [series.times[i] for i in kept]}
    nulled = 0
    for field_name, (lo, hi) in _AIR_BOUNDS.items():
        column = getattr(series, field_name)
        if not column:
            continue
        cleaned, n = _clean_column([column[i] for i in kept], lo, hi)
        updates[field_name] = cleaned
        nulled += n
    v.values_nulled = nulled
    if dropped:
        v.issues.append(
            f"sanitised: {dropped} duplicate timestamp row(s) collapsed "
            "(last value kept)")
    if nulled:
        v.issues.append(
            f"sanitised: {nulled} unusable value(s) set to missing")
    return series.model_copy(update=updates), v


def sanitise_weather_series(
    series: HourlyWeatherSeries, now: datetime | None = None
) -> tuple[HourlyWeatherSeries, SeriesValidation]:
    v = validate_weather_series(series, now=now)
    kept, dropped = _dedupe_sorted(series.times)
    updates: dict = {"times": [series.times[i] for i in kept]}
    nulled = 0
    for field_name, (lo, hi) in _WX_BOUNDS.items():
        column = getattr(series, field_name)
        if not column:
            continue
        cleaned, n = _clean_column([column[i] for i in kept], lo, hi)
        updates[field_name] = cleaned
        nulled += n
    v.values_nulled = nulled
    if dropped:
        v.issues.append(
            f"sanitised: {dropped} duplicate timestamp row(s) collapsed "
            "(last value kept)")
    if nulled:
        v.issues.append(
            f"sanitised: {nulled} unusable value(s) set to missing")
    return series.model_copy(update=updates), v


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)
