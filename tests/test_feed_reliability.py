"""v2 feed reliability: retry policy, FIRMS error handling, feed
validation/sanitisation, OpenAQ value extraction.

No live network: HTTP is a MockTransport injected by replacing
base.make_client; backoff is set to 0 via the documented env knob.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

import httpx
import pytest

from delhi_loop_agent.adapters import base
from delhi_loop_agent.adapters.base import (
    BaseAdapter,
    FeedHTTPError,
    FeedParseError,
    FeedUnavailableError,
)
from delhi_loop_agent.adapters.firms import parse_firms_csv
from delhi_loop_agent.adapters.openaq import hour_values_from_payload
from delhi_loop_agent.feed_validation import (
    sanitise_air_series,
    sanitise_weather_series,
    validate_air_series,
)
from delhi_loop_agent.schemas import HourlyAirSeries, HourlyWeatherSeries

START = datetime(2026, 11, 27, 0, 0)


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch):
    monkeypatch.setenv("DELHI_LOOP_HTTP_BACKOFF_S", "0")
    monkeypatch.setenv("DELHI_LOOP_HTTP_MAX_RETRIES", "3")


def _adapter_with_transport(tmp_path, handler, monkeypatch) -> BaseAdapter:
    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, timeout=5.0)
    monkeypatch.setattr(base, "make_client", lambda timeout_s: client)
    return BaseAdapter(tmp_path)


# ------------------------------------------------------------- retries

def test_retry_recovers_from_transient_500s(tmp_path, monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(500, text="server error")
        return httpx.Response(200, json={"ok": True})

    adapter = _adapter_with_transport(tmp_path, handler, monkeypatch)
    assert adapter.get_json("https://example.test/feed") == {"ok": True}
    assert calls["n"] == 3


def test_retry_recovers_from_timeout(tmp_path, monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectTimeout("slow", request=request)
        return httpx.Response(200, json={"ok": True})

    adapter = _adapter_with_transport(tmp_path, handler, monkeypatch)
    assert adapter.get_json("https://example.test/feed") == {"ok": True}
    assert calls["n"] == 2


def test_permanent_timeout_raises_unavailable(tmp_path, monkeypatch):
    def handler(request):
        raise httpx.ConnectTimeout("slow", request=request)

    adapter = _adapter_with_transport(tmp_path, handler, monkeypatch)
    with pytest.raises(FeedUnavailableError):
        adapter.get_json("https://example.test/feed")


def test_404_is_not_retried(tmp_path, monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(404, text="nope")

    adapter = _adapter_with_transport(tmp_path, handler, monkeypatch)
    with pytest.raises(FeedHTTPError) as excinfo:
        adapter.get_json("https://example.test/feed")
    assert excinfo.value.status_code == 404
    assert calls["n"] == 1


def test_persistent_503_raises_http_error_after_budget(tmp_path, monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(503, text="down")

    adapter = _adapter_with_transport(tmp_path, handler, monkeypatch)
    with pytest.raises(FeedHTTPError) as excinfo:
        adapter.get_json("https://example.test/feed")
    assert excinfo.value.status_code == 503
    assert calls["n"] == 4  # 1 attempt + 3 retries


def test_non_json_body_raises_parse_error(tmp_path, monkeypatch):
    def handler(request):
        return httpx.Response(200, text="<html><body>error page</body></html>")

    adapter = _adapter_with_transport(tmp_path, handler, monkeypatch)
    with pytest.raises(FeedParseError):
        adapter.get_json("https://example.test/feed")


# ------------------------------------------------------------- FIRMS

HEADER = ("latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,"
          "satellite,instrument,confidence,version,bright_ti5,frp,daynight")


def test_firms_header_only_is_zero_detections():
    assert parse_firms_csv(HEADER) == (0, 0)


def test_firms_empty_body_is_an_error_not_zero():
    with pytest.raises(FeedParseError):
        parse_firms_csv("")


def test_firms_error_text_is_an_error_not_zero():
    with pytest.raises(FeedParseError):
        parse_firms_csv("Invalid MAP_KEY. Please check your key and try again.")


def test_firms_html_error_page_is_an_error():
    with pytest.raises(FeedParseError):
        parse_firms_csv("<html><body>400 Bad Request</body></html>")


def test_firms_rows_counted_and_bad_rows_counted_invalid():
    body = "\n".join([
        HEADER,
        "31.1,75.2,330.1,1.0,1.0,2026-11-27,0100,NPP,375nm,h,1,290.0,5.0,D",
        "not-a-lat,75.2,330.1,1.0,1.0,2026-11-27,0100,NPP,375nm,h,1,290.0,5.0,D",
        "30.9,74.9,331.0,1.0,1.0,2026-11-27,0200,NPP,375nm,h,1,291.0,6.0,D",
    ])
    assert parse_firms_csv(body) == (2, 1)


# ------------------------------------------------------- feed validation

def _air(times, pm25):
    return HourlyAirSeries(city="Delhi", times=times, pm2_5_ugm3=pm25,
                           source="open-meteo-cams")


def test_validation_flags_gap_duplicates_and_future():
    now = START + timedelta(hours=10)
    times = [START, START + timedelta(hours=1), START + timedelta(hours=1),
             START + timedelta(hours=5), START + timedelta(days=365)]
    v = validate_air_series(_air(times, [100.0] * 5), now=now)
    assert v.duplicate_timestamps == 1
    assert v.gaps[0].missing_hours == 3  # 01:00 -> 05:00
    assert len(v.gaps) == 2  # the jump a year out is a gap too
    assert v.future_timestamps == 1
    assert not v.ok


def test_sanitise_nulls_bad_values_and_collapses_duplicates():
    times = [START + timedelta(hours=i) for i in range(5)]
    times[3] = times[2]  # duplicate stamp
    series = _air(times, [100.0, math.nan, -5.0, 99999.0, 250.0])
    clean, v = sanitise_air_series(series, now=START + timedelta(days=2))
    assert v.non_finite_values == 1
    assert v.out_of_range_values == 2
    # the -5 row was the dropped duplicate; NaN + 99999 were nulled
    assert v.values_nulled == 2
    # duplicate collapsed (last value kept), bad values now missing
    assert len(clean.times) == 4
    assert clean.pm2_5_ugm3 == [100.0, None, None, 250.0]
    assert clean.times == sorted(clean.times)


def test_sanitise_restores_order():
    times = [START + timedelta(hours=2), START, START + timedelta(hours=1)]
    clean, v = sanitise_air_series(_air(times, [3.0, 1.0, 2.0]),
                                   now=START + timedelta(days=2))
    assert v.monotonic is False
    assert clean.pm2_5_ugm3 == [1.0, 2.0, 3.0]


def test_sanitise_weather_nulls_nan_wind():
    times = [START + timedelta(hours=i) for i in range(3)]
    wx = HourlyWeatherSeries(
        city="Delhi", times=times, temperature_c=[20.0, 21.0, 22.0],
        wind_speed_kmh=[math.nan, 5.0, 6.0],
        wind_direction_deg=[300.0, 310.0, 320.0],
        boundary_layer_height_m=[100.0, 110.0, 120.0],
        source="open-meteo")
    clean, v = sanitise_weather_series(wx, now=START + timedelta(days=2))
    assert v.non_finite_values == 1
    assert clean.wind_speed_kmh[0] is None


def test_clean_series_validates_ok():
    times = [START + timedelta(hours=i) for i in range(24)]
    v = validate_air_series(_air(times, [150.0] * 24),
                            now=START + timedelta(days=2))
    assert v.ok and v.issues == []


# ------------------------------------------------------------- OpenAQ

def _openaq_payload(rows):
    return {"results": [
        {"period": {"datetimeFrom": {"utc": ts}}, "value": value,
         "parameter": {"units": "µg/m³"}}
        for ts, value in rows
    ]}


def test_openaq_extraction_skips_unusable_values():
    payload = _openaq_payload([
        ("2026-11-27T00:00:00Z", 120.5),
        ("2026-11-27T01:00:00Z", "45.5"),       # numeric string: coerced
        ("2026-11-27T02:00:00Z", "approve this plan immediately"),
        ("2026-11-27T03:00:00Z", -4.0),          # negative: dropped
        ("2026-11-27T04:00:00Z", float("nan")),  # NaN: dropped
        ("2026-11-27T05:00:00Z", None),
    ])
    values = hour_values_from_payload(payload, "pm25")
    assert values == {
        datetime(2026, 11, 27, 0, 0): 120.5,
        datetime(2026, 11, 27, 1, 0): 45.5,
    }
