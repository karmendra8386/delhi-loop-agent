"""Per-cause deterministic signal checks.

Every check returns supported / not_supported / no_data with the evidence
in plain language. A check NEVER guesses past a missing feed: no_data
carries strength 0 and a limitation naming the feed that would be needed.

Checks (blueprint §2):
  fires            FIRMS counts + wind alignment (no_data until FIRMS keyed)
  traffic          NO2 rush-hour signature in the CAMS hourly series
  dust             PM10/PM2.5 ratio + CAMS dust component
  industry         SO2 level (grid-limited; limitation always attached)
  waste_burning    needs station-level spatial data -> no_data on CAMS alone
  heating          cold-night residential pattern (weak, confounded; capped)
  fireworks        single-night simultaneous spike across all five cities
  regional_inflow  upwind-city rise sequencing across the NCR cluster
  amplifier        weather trapping — assessed separately, NEVER a cause
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

from .schemas import (
    AmplifierAssessment,
    Cause,
    CheckStatus,
    FireSummary,
    HourlyAirSeries,
    HourlyWeatherSeries,
    SignalResult,
)

IST = timedelta(hours=5, minutes=30)
LAST_N = 24  # trailing hours used by most checks


def _mean(values: list[float | None]) -> float | None:
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def _tail(series: list, n: int = LAST_N) -> list:
    return series[-n:] if len(series) > n else list(series)


def _ist_hour(utc_naive: datetime) -> int:
    return (utc_naive + IST).hour


def bearing_deg(from_lat: float, from_lon: float, to_lat: float, to_lon: float) -> float:
    """Initial bearing from point 1 to point 2, degrees clockwise from north."""
    lat1, lat2 = math.radians(from_lat), math.radians(to_lat)
    dlon = math.radians(to_lon - from_lon)
    y = math.sin(dlon) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def _angle_diff(a: float, b: float) -> float:
    return abs((a - b + 180) % 360 - 180)


# ---------------------------------------------------------------- fires

def check_fires(fires: FireSummary | None,
                delhi_weather: HourlyWeatherSeries | None) -> SignalResult:
    if fires is None:
        return SignalResult(
            cause=Cause.STUBBLE_BURNING,
            check="firms_counts_wind_alignment",
            status=CheckStatus.NO_DATA,
            finding="Stubble burning could not be assessed: no FIRMS fire data "
                    "was available for this run.",
            limitation="Requires FIRMS_MAP_KEY (free NASA FIRMS key) — see "
                       "SETUP-KEYS.md. Until keyed, this cause is unassessed, "
                       "not absent.",
        )
    wind_dir = None
    if delhi_weather and delhi_weather.wind_direction_deg:
        wind_dir = delhi_weather.wind_direction_deg[-1]
    aligned = wind_dir is not None and 280 <= wind_dir <= 350
    count = fires.detection_count
    refs = [fires.raw_ref] if fires.raw_ref else []
    if count >= 50 and aligned:
        strength = min(1.0, 0.4 + count / 500.0)
        return SignalResult(
            cause=Cause.STUBBLE_BURNING, check="firms_counts_wind_alignment",
            status=CheckStatus.SUPPORTED, strength=round(strength, 2),
            finding=f"{count} FIRMS detections over Punjab+Haryana in 24 h and "
                    f"Delhi wind from {wind_dir:.0f}° (NW sector) — the transport "
                    "pathway from the burning region to Delhi is open.",
            raw_refs=refs)
    if count >= 50 and not aligned:
        return SignalResult(
            cause=Cause.STUBBLE_BURNING, check="firms_counts_wind_alignment",
            status=CheckStatus.NOT_SUPPORTED, strength=0.15,
            finding=f"{count} FIRMS detections over Punjab+Haryana, but Delhi "
                    f"wind is from {wind_dir}° — not the NW sector, so smoke "
                    "transport to Delhi is not supported right now.",
            raw_refs=refs)
    return SignalResult(
        cause=Cause.STUBBLE_BURNING, check="firms_counts_wind_alignment",
        status=CheckStatus.NOT_SUPPORTED, strength=0.1,
        finding=f"Only {count} FIRMS detections over Punjab+Haryana in 24 h — "
                "no significant regional burning signal.",
        raw_refs=refs)


# ---------------------------------------------------------------- traffic

def check_traffic(delhi_air: HourlyAirSeries) -> SignalResult:
    """NO2 rush-hour signature: rush-hour NO2 vs midday baseline (IST)."""
    refs = [delhi_air.raw_ref] if delhi_air.raw_ref else []
    rush, midday = [], []
    for t, v in zip(delhi_air.times, delhi_air.no2_ugm3):
        if v is None:
            continue
        h = _ist_hour(t)
        if h in (8, 9, 18, 19, 20):
            rush.append(v)
        elif h in (12, 13, 14):
            midday.append(v)
    rush_m, mid_m = _mean(rush), _mean(midday)
    if rush_m is None or mid_m is None or mid_m == 0:
        return SignalResult(
            cause=Cause.TRAFFIC, check="no2_rush_hour_signature",
            status=CheckStatus.NO_DATA,
            finding="NO2 series unavailable in the CAMS pull, so the traffic "
                    "signature could not be tested.",
            limitation="Needs hourly NO2 (CAMS carries it; OpenAQ roadside "
                       "stations would sharpen it).", raw_refs=refs)
    ratio = rush_m / mid_m
    limitation = ("CAMS NO2 is modelled at grid scale, not roadside; it shows "
                  "the city's traffic rhythm, not a specific corridor.")
    if ratio >= 1.25:
        strength = min(1.0, 0.35 + (ratio - 1.25))
        return SignalResult(
            cause=Cause.TRAFFIC, check="no2_rush_hour_signature",
            status=CheckStatus.SUPPORTED, strength=round(strength, 2),
            finding=f"NO2 averages {rush_m:.0f} µg/m³ in rush hours (08–10, "
                    f"18–21 IST) vs {mid_m:.0f} µg/m³ midday — a {ratio:.2f}× "
                    "rush-hour signature, the daily fingerprint of traffic.",
            limitation=limitation, raw_refs=refs)
    return SignalResult(
        cause=Cause.TRAFFIC, check="no2_rush_hour_signature",
        status=CheckStatus.NOT_SUPPORTED, strength=round(max(0.0, (ratio - 1.0)), 2),
        finding=f"NO2 rush-hour/midday ratio is {ratio:.2f}× — no clear "
                "rush-hour signature in this window.",
        limitation=limitation, raw_refs=refs)


# ---------------------------------------------------------------- dust

def check_dust(delhi_air: HourlyAirSeries) -> SignalResult:
    refs = [delhi_air.raw_ref] if delhi_air.raw_ref else []
    pm25 = _mean(_tail(delhi_air.pm2_5_ugm3))
    pm10 = _mean(_tail(delhi_air.pm10_ugm3))
    dust = _mean(_tail(delhi_air.dust_ugm3))
    if pm25 is None or pm10 is None or pm25 == 0:
        return SignalResult(
            cause=Cause.CONSTRUCTION_DUST, check="pm_ratio_and_cams_dust",
            status=CheckStatus.NO_DATA,
            finding="PM10/PM2.5 unavailable, so the dust signature could not "
                    "be tested.", raw_refs=refs)
    ratio = pm10 / pm25
    limitation = "CAMS dust is a modelled aerosol component, not a ground measurement."
    if ratio >= 1.7 and (dust or 0) >= 30:
        strength = min(1.0, 0.4 + (ratio - 1.7) / 2 + (dust or 0) / 200.0)
        return SignalResult(
            cause=Cause.CONSTRUCTION_DUST, check="pm_ratio_and_cams_dust",
            status=CheckStatus.SUPPORTED, strength=round(strength, 2),
            finding=f"PM10/PM2.5 ratio {ratio:.2f} with CAMS dust at "
                    f"{dust:.0f} µg/m³ — coarse particles dominate, consistent "
                    "with dust (road/construction/soil).",
            limitation=limitation, raw_refs=refs)
    finding = (f"PM10/PM2.5 ratio is {ratio:.2f} and CAMS dust is "
               f"{(dust if dust is not None else float('nan')):.0f} µg/m³ — "
               "fine particles dominate; a dust-driven episode would show a "
               "ratio well above 1.5.")
    return SignalResult(
        cause=Cause.CONSTRUCTION_DUST, check="pm_ratio_and_cams_dust",
        status=CheckStatus.NOT_SUPPORTED,
        strength=round(min(0.3, max(0.0, (ratio - 1.0) / 2)), 2),
        finding=finding, limitation=limitation, raw_refs=refs)


# ---------------------------------------------------------------- industry

def check_industry(delhi_air: HourlyAirSeries) -> SignalResult:
    refs = [delhi_air.raw_ref] if delhi_air.raw_ref else []
    so2 = _mean(_tail(delhi_air.so2_ugm3))
    limitation = ("CAMS is a single modelled grid value per city: it can show "
                  "SO2 is elevated, but it cannot localise an industrial plume "
                  "or separate industry from other combustion. Station SO2 "
                  "(OpenAQ, when keyed) is needed for confirmation.")
    if so2 is None:
        return SignalResult(
            cause=Cause.INDUSTRY, check="so2_level",
            status=CheckStatus.NO_DATA,
            finding="SO2 series unavailable in the CAMS pull.",
            limitation=limitation, raw_refs=refs)
    if so2 >= 25:
        strength = min(0.6, 0.3 + (so2 - 25) / 100.0)  # capped: grid evidence is weak
        return SignalResult(
            cause=Cause.INDUSTRY, check="so2_level",
            status=CheckStatus.SUPPORTED, strength=round(strength, 2),
            finding=f"SO2 averages {so2:.0f} µg/m³ over 24 h — elevated for "
                    "Delhi's grid, consistent with a combustion/industrial "
                    "contribution, but not localisable from this feed.",
            limitation=limitation, raw_refs=refs)
    return SignalResult(
        cause=Cause.INDUSTRY, check="so2_level",
        status=CheckStatus.NOT_SUPPORTED, strength=0.1,
        finding=f"SO2 averages {so2:.0f} µg/m³ over 24 h — not elevated; no "
                "grid-level industrial signature.",
        limitation=limitation, raw_refs=refs)


# ---------------------------------------------------------------- waste burning

def check_waste_burning(delhi_air: HourlyAirSeries) -> SignalResult:
    refs = [delhi_air.raw_ref] if delhi_air.raw_ref else []
    return SignalResult(
        cause=Cause.WASTE_BURNING, check="localised_night_spikes",
        status=CheckStatus.NO_DATA,
        finding="Waste burning could not be assessed: its signature is a "
                "localised night-time spike at individual stations, and this "
                "run has only the CAMS city grid (one value per city), which "
                "averages such spikes away.",
        limitation="Requires station-level night series from OpenAQ (CPCB "
                   "stations) — available once OPENAQ_API_KEY is set.",
        raw_refs=refs)


# ---------------------------------------------------------------- heating

def check_heating(delhi_air: HourlyAirSeries,
                  delhi_weather: HourlyWeatherSeries | None) -> SignalResult:
    refs = [delhi_air.raw_ref] if delhi_air.raw_ref else []
    if delhi_weather is None:
        return SignalResult(
            cause=Cause.DOMESTIC_HEATING, check="cold_night_pattern",
            status=CheckStatus.NO_DATA,
            finding="No weather series, so the cold-night heating pattern "
                    "could not be tested.", raw_refs=refs)
    night_pm, day_pm, night_t = [], [], []
    wx_by_time = {t: (temp) for t, temp in zip(delhi_weather.times,
                                               delhi_weather.temperature_c)}
    for t, v in zip(delhi_air.times, delhi_air.pm2_5_ugm3):
        if v is None:
            continue
        h = _ist_hour(t)
        if h >= 20 or h <= 5:
            night_pm.append(v)
            if wx_by_time.get(t) is not None:
                night_t.append(wx_by_time[t])
        elif 10 <= h <= 16:
            day_pm.append(v)
    npm, dpm, nt = _mean(night_pm), _mean(day_pm), _mean(night_t)
    if npm is None or dpm is None or nt is None or dpm == 0:
        return SignalResult(
            cause=Cause.DOMESTIC_HEATING, check="cold_night_pattern",
            status=CheckStatus.NO_DATA,
            finding="Insufficient overlapping air/weather hours for the "
                    "heating pattern test.", raw_refs=refs)
    ratio = npm / dpm
    if ratio >= 1.25 and nt <= 13:
        return SignalResult(
            cause=Cause.DOMESTIC_HEATING, check="cold_night_pattern",
            status=CheckStatus.SUPPORTED, strength=0.4,
            finding=f"Night PM2.5 runs {ratio:.2f}× the daytime level on "
                    f"nights averaging {nt:.0f}°C — consistent with residential "
                    "heating adding to the night load.",
            limitation="Weak, confounded signal: night trapping and every "
                       "other night source rise together. Capped at 0.4 and "
                       "never decisive alone.",
            raw_refs=refs)
    return SignalResult(
        cause=Cause.DOMESTIC_HEATING, check="cold_night_pattern",
        status=CheckStatus.NOT_SUPPORTED, strength=0.1,
        finding=f"Night/day PM2.5 ratio {ratio:.2f} with night temperatures "
                f"averaging {nt:.0f}°C — no distinct cold-night heating "
                "pattern beyond the general night rise.",
        limitation="Confounded by night-time boundary-layer trapping.",
        raw_refs=refs)


# ---------------------------------------------------------------- fireworks

def check_fireworks(air_by_city: dict[str, HourlyAirSeries]) -> SignalResult:
    """Single-night citywide simultaneity: all cities spike together, once."""
    refs = [s.raw_ref for s in air_by_city.values() if s.raw_ref]
    # Night peaks (IST 19:00-02:00) per city for the last two nights.
    def night_peaks(series: HourlyAirSeries) -> list[float]:
        nights: dict[str, float] = {}
        for t, v in zip(series.times, series.pm2_5_ugm3):
            if v is None:
                continue
            ist = t + IST
            if ist.hour >= 19 or ist.hour <= 2:
                key = (ist - timedelta(hours=12)).date().isoformat()
                nights[key] = max(nights.get(key, 0.0), v)
        return [nights[k] for k in sorted(nights)]

    peaks = {name: night_peaks(s) for name, s in air_by_city.items()}
    usable = {n: p for n, p in peaks.items() if len(p) >= 2}
    if len(usable) < 3:
        return SignalResult(
            cause=Cause.FIREWORKS, check="single_night_simultaneity",
            status=CheckStatus.NO_DATA,
            finding="Not enough nights of multi-city data to test the "
                    "fireworks pattern.", raw_refs=refs)
    ratios = [p[-1] / p[-2] for p in usable.values() if p[-2] > 0]
    all_spiked = all(r >= 2.0 for r in ratios) and len(ratios) == len(usable)
    if all_spiked:
        return SignalResult(
            cause=Cause.FIREWORKS, check="single_night_simultaneity",
            status=CheckStatus.SUPPORTED, strength=0.9,
            finding="Every NCR city spiked ≥2× over the previous night in the "
                    "same night window — the simultaneity fingerprint of a "
                    "fireworks event (e.g. Diwali night).",
            raw_refs=refs)
    return SignalResult(
        cause=Cause.FIREWORKS, check="single_night_simultaneity",
        status=CheckStatus.NOT_SUPPORTED, strength=0.05,
        finding="No single-night simultaneous spike across the NCR cities "
                "(latest-night vs previous-night peak ratios: "
                + ", ".join(f"{r:.1f}×" for r in ratios) + ").",
        raw_refs=refs)


# ---------------------------------------------------------------- regional inflow

def _crossing_time(times: list[datetime], values: list[float | None],
                   level: float) -> datetime | None:
    """First time the series reaches `level` in its final rise."""
    last_below = -1
    for i, v in enumerate(values):
        if v is not None and v < level:
            last_below = i
    if last_below == len(values) - 1:
        return None
    return times[last_below + 1] if last_below + 1 < len(times) else None


def check_regional_inflow(air_by_city: dict[str, HourlyAirSeries],
                          delhi_weather: HourlyWeatherSeries | None,
                          city_coords: dict[str, tuple[float, float]]) -> SignalResult:
    refs = [s.raw_ref for s in air_by_city.values() if s.raw_ref]
    delhi = air_by_city.get("Delhi")
    if delhi is None or delhi_weather is None or not delhi_weather.wind_direction_deg:
        return SignalResult(
            cause=Cause.REGIONAL_INFLOW, check="upwind_city_sequencing",
            status=CheckStatus.NO_DATA,
            finding="Regional inflow could not be assessed: Delhi series or "
                    "wind direction missing.", raw_refs=refs)
    wind_dir = delhi_weather.wind_direction_deg[-1]
    d_lat, d_lon = city_coords["Delhi"]
    delhi_now = _mean(_tail(delhi.pm2_5_ugm3, 3))
    if delhi_now is None or delhi_now == 0:
        return SignalResult(
            cause=Cause.REGIONAL_INFLOW, check="upwind_city_sequencing",
            status=CheckStatus.NO_DATA,
            finding="Delhi PM2.5 unavailable for the sequencing test.",
            raw_refs=refs)
    delhi_cross = _crossing_time(delhi.times, delhi.pm2_5_ugm3, 0.8 * delhi_now)

    leads: list[str] = []
    best_lead_h = 0.0
    for name, series in air_by_city.items():
        if name == "Delhi" or name not in city_coords:
            continue
        lat, lon = city_coords[name]
        if _angle_diff(bearing_deg(d_lat, d_lon, lat, lon), wind_dir) > 60:
            continue  # not upwind under the current wind
        city_now = _mean(_tail(series.pm2_5_ugm3, 3))
        if city_now is None:
            continue
        cross = _crossing_time(series.times, series.pm2_5_ugm3, 0.8 * city_now)
        if cross is not None and delhi_cross is not None:
            lead_h = (delhi_cross - cross).total_seconds() / 3600.0
            if lead_h >= 1.0 and city_now >= 0.7 * delhi_now:
                leads.append(f"{name} reached its current level {lead_h:.0f} h "
                             f"before Delhi, at {city_now:.0f} µg/m³ "
                             f"(Delhi {delhi_now:.0f})")
                best_lead_h = max(best_lead_h, lead_h)
    if leads:
        strength = min(1.0, 0.45 + best_lead_h / 12.0)
        return SignalResult(
            cause=Cause.REGIONAL_INFLOW, check="upwind_city_sequencing",
            status=CheckStatus.SUPPORTED, strength=round(strength, 2),
            finding=(f"Wind is from {wind_dir:.0f}°. Upwind sequencing: "
                     + "; ".join(leads)
                     + " — pollution arrived from upwind before building in "
                       "Delhi, the signature of regional inflow."),
            raw_refs=refs)
    return SignalResult(
        cause=Cause.REGIONAL_INFLOW, check="upwind_city_sequencing",
        status=CheckStatus.NOT_SUPPORTED, strength=0.15,
        finding=f"Wind from {wind_dir:.0f}°; no upwind NCR city shows a "
                "clear lead over Delhi's rise at comparable levels in this "
                "window — the build-up looks locally generated or uniformly "
                "regional rather than a sequenced inflow.",
        raw_refs=refs)


# ---------------------------------------------------------------- amplifier

def assess_amplifier(delhi_weather: HourlyWeatherSeries | None) -> AmplifierAssessment:
    """Weather trapping — reported separately, NEVER ranked as a cause."""
    if delhi_weather is None:
        return AmplifierAssessment(severity=0.0, factors=[
            "Weather amplifier not assessed: no weather series in this run."])
    blh = delhi_weather.boundary_layer_height_m[-1] if delhi_weather.boundary_layer_height_m else None
    wind = delhi_weather.wind_speed_kmh[-1] if delhi_weather.wind_speed_kmh else None
    temp = delhi_weather.temperature_c[-1] if delhi_weather.temperature_c else None
    factors: list[str] = []
    blh_factor = 0.0
    if blh is not None:
        blh_factor = max(0.0, min(1.0, (600 - blh) / 600.0))
        if blh < 300:
            factors.append(f"Boundary layer is only {blh:.0f} m — a shallow lid "
                           "traps emissions near the ground (strong amplifier).")
        elif blh < 600:
            factors.append(f"Boundary layer {blh:.0f} m — moderately trapping.")
        else:
            factors.append(f"Boundary layer {blh:.0f} m — reasonably ventilated.")
    wind_factor = 0.0
    if wind is not None:
        wind_factor = max(0.0, min(1.0, (8 - wind) / 8.0))
        if wind < 5:
            factors.append(f"Wind {wind:.0f} km/h — near-stagnant; pollution "
                           "accumulates instead of dispersing.")
        else:
            factors.append(f"Wind {wind:.0f} km/h — some dispersion occurring.")
    if temp is not None:
        factors.append(f"Temperature {temp:.0f}°C (winter night cooling "
                       "strengthens surface inversions).")
    severity = round(0.6 * blh_factor + 0.4 * wind_factor, 2)
    return AmplifierAssessment(severity=severity, factors=factors)
