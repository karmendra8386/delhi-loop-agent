"""Episode detector — deterministic rules, no model.

Detection rule over the Delhi cluster series (CAMS grid now; station-level
when OpenAQ is keyed):

  * Rolling 24-h CPCB-style AQI (from PM2.5/PM10 means) is computed hourly.
  * An episode fires when the rolling AQI is at/above the Poor threshold
    (201) for at least MIN_PERSISTENCE_HOURS consecutive hours, OR the
    current rolling AQI is at/above 301 (Very Poor) at the latest hour.
  * The Episode carries the full evidence snapshot: the values, the window,
    the persistence count, the 6-h rate of rise, and raw-file provenance.

The detector scans a full series, so the same code serves live mode and
the Nov 2024 replay: `detect_latest` for the live tail, `scan_episodes`
for a historical window.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .aqi import aqi_band, cpcb_aqi, grap_stage
from .schemas import Episode, HourlyAirSeries

POOR_THRESHOLD = 201.0
VERY_POOR_THRESHOLD = 301.0
MIN_PERSISTENCE_HOURS = 6
ROLLING_WINDOW_H = 24


def rolling_aqi_series(air: HourlyAirSeries) -> list[tuple[datetime, float]]:
    """(time, CPCB AQI) for every hour with a full 24-h trailing window."""
    out: list[tuple[datetime, float]] = []
    pm25, pm10, times = air.pm2_5_ugm3, air.pm10_ugm3, air.times
    for i in range(len(times)):
        if i + 1 < ROLLING_WINDOW_H:
            continue
        w25 = [v for v in pm25[i + 1 - ROLLING_WINDOW_H: i + 1] if v is not None]
        w10 = [v for v in pm10[i + 1 - ROLLING_WINDOW_H: i + 1] if v is not None]
        if len(w25) < ROLLING_WINDOW_H * 0.75 and len(w10) < ROLLING_WINDOW_H * 0.75:
            continue  # not enough data to state a 24-h mean honestly
        aqi = cpcb_aqi(
            sum(w25) / len(w25) if w25 else None,
            sum(w10) / len(w10) if w10 else None,
        )
        if aqi is not None:
            out.append((times[i], aqi))
    return out


def _persistence_ending_at(aqis: list[tuple[datetime, float]], idx: int) -> int:
    """Consecutive hours at/above the Poor threshold ending at idx."""
    n = 0
    j = idx
    while j >= 0 and aqis[j][1] >= POOR_THRESHOLD:
        n += 1
        j -= 1
    return n


def _make_episode(air: HourlyAirSeries, aqis: list[tuple[datetime, float]],
                  idx: int) -> Episode:
    when, aqi = aqis[idx]
    persistence = _persistence_ending_at(aqis, idx)
    rise = aqi - aqis[idx - 6][1] if idx >= 6 else 0.0
    # Peak/current PM2.5 over the trailing 24 h of raw hourly values.
    pos = air.times.index(when) if when in air.times else len(air.times) - 1
    window = [v for v in air.pm2_5_ugm3[max(0, pos - 23): pos + 1] if v is not None]
    return Episode(
        episode_id=f"DEL-{when.strftime('%Y%m%dT%H')}Z",
        detected_at=when,
        cpcb_aqi_24h=round(aqi, 1),
        aqi_band=aqi_band(aqi),
        grap_stage=grap_stage(aqi),
        persistence_hours=persistence,
        rate_of_rise_aqi_per_6h=round(rise, 1),
        peak_pm2_5_ugm3=round(max(window), 1) if window else 0.0,
        current_pm2_5_ugm3=round(window[-1], 1) if window else 0.0,
        evidence={
            "rule": (
                f"rolling 24-h CPCB AQI >= {POOR_THRESHOLD:.0f} for "
                f">= {MIN_PERSISTENCE_HOURS} consecutive hours, or >= "
                f"{VERY_POOR_THRESHOLD:.0f} at the latest hour"
            ),
            "rolling_aqi": round(aqi, 1),
            "persistence_hours": persistence,
            "rate_of_rise_aqi_per_6h": round(rise, 1),
            "source": air.source,
            "note": "CAMS modelled grid values; station truth via OpenAQ when keyed.",
        },
        raw_refs=[air.raw_ref] if air.raw_ref else [],
    )


def detect_latest(air: HourlyAirSeries) -> Episode | None:
    """Episode at the tail of the series, if the rule fires there."""
    aqis = rolling_aqi_series(air)
    if not aqis:
        return None
    idx = len(aqis) - 1
    persistence = _persistence_ending_at(aqis, idx)
    if persistence >= MIN_PERSISTENCE_HOURS or aqis[idx][1] >= VERY_POOR_THRESHOLD:
        return _make_episode(air, aqis, idx)
    return None


def scan_episodes(air: HourlyAirSeries) -> list[Episode]:
    """All distinct episodes in a (historical) series — replay support.

    An episode run starts at the first hour the rule fires and is reported
    once, at its peak-AQI hour.
    """
    aqis = rolling_aqi_series(air)
    episodes: list[Episode] = []
    in_run = False
    run_peak_idx = -1
    for i, (_, aqi) in enumerate(aqis):
        fires = _persistence_ending_at(aqis, i) >= MIN_PERSISTENCE_HOURS or aqi >= VERY_POOR_THRESHOLD
        if fires:
            if not in_run or aqi > aqis[run_peak_idx][1]:
                run_peak_idx = i
            in_run = True
        elif in_run:
            episodes.append(_make_episode(air, aqis, run_peak_idx))
            in_run = False
            run_peak_idx = -1
    if in_run and run_peak_idx >= 0:
        episodes.append(_make_episode(air, aqis, run_peak_idx))
    return episodes


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def hours_ago(when: datetime, hours: float) -> datetime:
    return when - timedelta(hours=hours)
