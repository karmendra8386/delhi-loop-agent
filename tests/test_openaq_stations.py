"""OpenAQ station wiring: selection, series parsing, and the two signal
checks that consume station data (waste burning, industry).

No live network anywhere: the adapter is driven through a fake get_json,
and the checks through fabricated station series in the existing style.
"""

from datetime import datetime, timedelta, timezone

import pytest

from delhi_loop_agent import signals
from delhi_loop_agent.adapters.openaq import OpenAQAdapter, select_stations
from delhi_loop_agent.attribution import attribute_episode
from delhi_loop_agent.config import Settings
from delhi_loop_agent.pipeline import _fetch_stations
from delhi_loop_agent.schemas import (
    Cause,
    CheckStatus,
    Episode,
    HourlyAirSeries,
    HourlyWeatherSeries,
)

START = datetime(2026, 11, 24)  # UTC-naive, as the adapters return
IST = timedelta(hours=5, minutes=30)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _loc(loc_id, provider="CPCB", last=None, mobile=False, params=("pm25",)):
    return {
        "id": loc_id,
        "name": f"Station {loc_id}",
        "provider": {"id": 1, "name": provider} if provider else None,
        "isMobile": mobile,
        "datetimeLast": {"utc": _iso(last)} if last else None,
        "sensors": [
            {"id": loc_id * 100 + i, "name": f"{p} µg/m³",
             "parameter": {"id": i, "name": p, "units": "µg/m³"}}
            for i, p in enumerate(params)
        ],
    }


# ------------------------------------------------------------- selection

def test_select_stations_filters_and_prefers_gov():
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    recent = now - timedelta(hours=2)
    stale = now - timedelta(days=3000)
    locs = [
        _loc(1, provider="CPCB", last=recent),
        _loc(2, provider="DPCC", last=recent),
        _loc(3, provider="CPCB", last=stale),               # dead feed
        _loc(4, provider="CPCB", last=recent, mobile=True),  # mobile
        _loc(5, provider="CPCB", last=recent, params=("no2",)),  # no PM2.5
        _loc(6, provider="Other", last=recent),
        _loc(7, provider="CPCB", last=None),                 # no recency info
    ]
    picked = select_stations(locs, now=now)
    assert [l["id"] for l in picked] == [1, 2, 6]  # gov first, then others


def test_select_stations_caps():
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    recent = now - timedelta(hours=1)
    locs = [_loc(i, last=recent) for i in range(20)]
    assert len(select_stations(locs, max_stations=12, now=now)) == 12


# ------------------------------------------------------------- adapter

def _hours_payload(values_by_hour: dict[datetime, float], param="pm25",
                   units="µg/m³"):
    return {"results": [
        {"value": v, "parameter": {"name": param, "units": units},
         "period": {"datetimeFrom": {"utc": _iso(t)}}}
        for t, v in sorted(values_by_hour.items())
    ]}


class FakeOpenAQ(OpenAQAdapter):
    """Routes get_json by URL substring to canned payloads."""

    def __init__(self, settings, routes):
        super().__init__(settings)
        self._routes = routes

    def get_json(self, url, params=None, headers=None):
        for needle, payload in self._routes:
            if needle in url:
                return payload
        raise AssertionError(f"unexpected URL: {url}")


def _settings(tmp_path):
    return Settings(data_dir=tmp_path, openaq_api_key="test-key")


def test_fetch_station_series_parses_converts_and_falls_back(tmp_path):
    now = datetime.now(timezone.utc).replace(tzinfo=None, minute=0, second=0)
    base = now - timedelta(hours=3)
    hours = {base + timedelta(hours=i): 100.0 + i for i in range(3)}
    loc_a = _loc(1, params=("pm25", "so2"))
    # Station A sensors: pm25 ids 100 (canned below) — _loc gives sensor
    # ids 100 (pm25) and 101 (so2). Add a newer dead pm25 sensor 999.
    loc_a["sensors"].append({"id": 999, "name": "pm25 µg/m³",
                             "parameter": {"id": 2, "name": "pm25",
                                           "units": "µg/m³"}})
    loc_a["datetimeLast"] = {"utc": _iso(now)}
    locations = {"results": [loc_a]}
    routes = [
        ("/locations", locations),
        ("/sensors/999/hours", {"results": []}),          # newest is dead
        ("/sensors/100/hours", _hours_payload(hours)),     # fallback wins
        ("/sensors/101/hours", _hours_payload(             # SO2 in ppb
            {base: 10.0}, param="so2", units="ppb")),
    ]
    adapter = FakeOpenAQ(_settings(tmp_path), routes)
    series = adapter.fetch_station_series(28.6139, 77.2090)
    assert len(series) == 1
    s = series[0]
    assert s.source == "openaq"
    assert s.pm2_5_ugm3 == [100.0, 101.0, 102.0]
    assert s.so2_ugm3[0] == pytest.approx(26.2)  # 10 ppb × 2.62 µg/m³/ppb
    assert s.raw_ref and "station_series_1" in s.raw_ref


def test_fetch_station_series_unkeyed_raises(tmp_path):
    adapter = OpenAQAdapter(Settings(data_dir=tmp_path, openaq_api_key=None))
    try:
        adapter.fetch_station_series(28.6139, 77.2090)
        raise AssertionError("expected MissingKeyError")
    except Exception as exc:
        assert type(exc).__name__ == "MissingKeyError"


def test_pipeline_fetch_stations_unkeyed_is_none(tmp_path):
    series, err, validations = _fetch_stations(
        Settings(data_dir=tmp_path, openaq_api_key=None))
    assert series is None and err is None and validations == []


# ------------------------------------------------------------- checks

def station_series(name, night_pm, day_pm, hours=72):
    times = [START + timedelta(hours=i) for i in range(hours)]
    values = []
    for t in times:
        h = (t + IST).hour
        if h >= 20 or h <= 5:
            values.append(night_pm)
        elif 10 <= h <= 16:
            values.append(day_pm)
        else:
            values.append((night_pm + day_pm) / 2)
    return HourlyAirSeries(city=name, times=times, pm2_5_ugm3=values,
                           source="openaq", raw_ref=f"raw-{name}")


def cams_air(so2=10.0):
    n = 96
    times = [START + timedelta(hours=i) for i in range(n)]
    return HourlyAirSeries(
        city="Delhi", times=times, pm2_5_ugm3=[200.0] * n,
        pm10_ugm3=[210.0] * n, no2_ugm3=[30.0] * n,
        so2_ugm3=[so2] * n if so2 is not None else [None] * n,
        dust_ugm3=[2.0] * n, raw_ref="cams-fixture")


def test_waste_burning_localised_spike_supported():
    stations = [station_series(f"S{i}", 200.0, 150.0) for i in range(3)]
    stations.append(station_series("Hotspot", 400.0, 150.0))
    r = signals.check_waste_burning(cams_air(), stations)
    assert r.status is CheckStatus.SUPPORTED
    assert "Hotspot" in r.finding
    assert 0 < r.strength <= 0.7


def test_waste_burning_uniform_night_not_supported():
    stations = [station_series(f"S{i}", 200.0, 150.0) for i in range(4)]
    r = signals.check_waste_burning(cams_air(), stations)
    assert r.status is CheckStatus.NOT_SUPPORTED
    assert "uniform" in r.finding


def test_waste_burning_no_fetch_text():
    r = signals.check_waste_burning(cams_air(), None)
    assert r.status is CheckStatus.NO_DATA
    assert "OpenAQ" in (r.limitation or "")
    assert "not set" in (r.limitation or "")


def test_waste_burning_fetch_failed_text():
    r = signals.check_waste_burning(
        cams_air(), [], station_fetch_error="HTTPStatusError: 500")
    assert r.status is CheckStatus.NO_DATA
    assert "is set" in (r.limitation or "")
    assert "failed" in (r.limitation or "")


def test_waste_burning_too_few_stations():
    stations = [station_series("Only", 400.0, 150.0)]
    r = signals.check_waste_burning(cams_air(), stations)
    assert r.status is CheckStatus.NO_DATA
    assert "only 1" in r.finding


def _station_so2(name, value):
    s = station_series(name, 200.0, 150.0)
    s.so2_ugm3 = [value] * len(s.times)
    return s


def test_industry_station_so2_corroborates():
    stations = [_station_so2(f"S{i}", 30.0) for i in range(3)]
    r = signals.check_industry(cams_air(so2=84.0), stations)
    assert r.status is CheckStatus.SUPPORTED
    assert "corroborates the grid" in r.finding
    assert "30 µg/m³" in r.finding


def test_industry_station_so2_disagrees():
    stations = [_station_so2(f"S{i}", 5.0) for i in range(3)]
    r = signals.check_industry(cams_air(so2=84.0), stations)
    assert r.status is CheckStatus.SUPPORTED  # grid still drives the call
    assert "does not corroborate" in r.finding


def test_industry_from_stations_when_grid_missing():
    stations = [_station_so2(f"S{i}", 40.0) for i in range(3)]
    r = signals.check_industry(cams_air(so2=None), stations)
    assert r.status is CheckStatus.SUPPORTED
    assert "station SO2 median" in r.finding


def test_industry_unkeyed_text_unchanged():
    r = signals.check_industry(cams_air(so2=84.0), None)
    assert "when keyed" in (r.limitation or "")


# ------------------------------------------------------------- integration

def test_attribute_episode_consumes_stations():
    air = cams_air()
    five = {"Delhi": air}
    for name in ("Gurugram", "Noida", "Ghaziabad", "Faridabad"):
        five[name] = air.model_copy(update={"city": name})
    n = 96
    times = [START + timedelta(hours=i) for i in range(n)]
    wx = {"Delhi": HourlyWeatherSeries(
        city="Delhi", times=times, temperature_c=[18.0] * n,
        wind_speed_kmh=[10.0] * n, wind_direction_deg=[270.0] * n,
        boundary_layer_height_m=[800.0] * n, raw_ref="wx-fixture")}
    ep = Episode(
        episode_id="DEL-TEST", detected_at=START + timedelta(days=3),
        cpcb_aqi_24h=340.0, aqi_band="Very Poor", grap_stage=2,
        persistence_hours=48, rate_of_rise_aqi_per_6h=10.0,
        peak_pm2_5_ugm3=220.0, current_pm2_5_ugm3=200.0)
    stations = [station_series(f"S{i}", 200.0, 150.0) for i in range(3)]
    stations.append(station_series("Hotspot", 400.0, 150.0))
    result = attribute_episode(ep, five, wx, None, stations=stations)
    waste = next(r for r in result.signal_results
                 if r.cause is Cause.WASTE_BURNING)
    assert waste.status is CheckStatus.SUPPORTED
    assert Cause.WASTE_BURNING in {h.cause for h in result.hypotheses}
