"""Detector + CPCB AQI tests (deterministic rules; synthetic fixtures)."""

from datetime import datetime, timedelta

from delhi_loop_agent import aqi
from delhi_loop_agent.detector import detect_latest, rolling_aqi_series, scan_episodes
from delhi_loop_agent.schemas import HourlyAirSeries


def series(pm25: list[float], pm10: list[float] | None = None,
           start: datetime = datetime(2026, 11, 20)) -> HourlyAirSeries:
    n = len(pm25)
    return HourlyAirSeries(
        city="Delhi",
        times=[start + timedelta(hours=i) for i in range(n)],
        pm2_5_ugm3=pm25,
        pm10_ugm3=pm10 if pm10 is not None else list(pm25),
        raw_ref="test-fixture",
    )


def test_cpcb_breakpoints():
    assert aqi.sub_index(30, aqi.PM25_BREAKPOINTS) == 50
    assert aqi.sub_index(120, aqi.PM25_BREAKPOINTS) == 300
    assert aqi.sub_index(250, aqi.PM25_BREAKPOINTS) == 400
    assert aqi.sub_index(900, aqi.PM25_BREAKPOINTS) == 500  # capped
    assert aqi.aqi_band(345.7) == "Very Poor"
    assert aqi.grap_stage(345.7) == 2
    assert aqi.grap_stage(460) == 4
    assert aqi.grap_stage(150) is None


def test_detector_fires_on_sustained_poor_air():
    # 4 days at PM2.5 200 (24-h CPCB AQI ~368, Very Poor)
    ep = detect_latest(series([200.0] * 96))
    assert ep is not None
    assert ep.aqi_band == "Very Poor"
    assert ep.grap_stage == 2
    assert ep.persistence_hours >= 6
    assert ep.raw_refs == ["test-fixture"]


def test_detector_silent_on_clean_air():
    assert detect_latest(series([20.0] * 96)) is None


def test_detector_needs_persistence_below_very_poor():
    # Brief 3-h spike to Poor-band levels only: rolling AQI stays low.
    vals = [40.0] * 93 + [130.0] * 3
    assert detect_latest(series(vals)) is None


def test_scan_finds_episode_in_window():
    vals = [30.0] * 48 + [220.0] * 72 + [30.0] * 48
    eps = scan_episodes(series(vals))
    assert len(eps) == 1
    assert eps[0].peak_pm2_5_ugm3 == 220.0


def test_rolling_series_needs_full_window():
    aqis = rolling_aqi_series(series([200.0] * 30))
    assert len(aqis) == 30 - 24 + 1
