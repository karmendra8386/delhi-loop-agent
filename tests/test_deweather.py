"""Phase 5 tests: deweathering (meteorological normalisation).

The synthetic truth is a known linear weather model, so the fit has
something exact to recover:
  * baseline: PM2.5 driven only by wind + boundary-layer height;
  * period: the wind drops (weather alone would add +20 µg/m³) AND
    emissions rise by +50 µg/m³ — raw delta reads ~+70, and the
    deweathered delta must hand back ~+50, always beside the raw delta.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from delhi_loop_agent.deweather import compare_period, fit_baseline
from delhi_loop_agent.schemas import HourlyAirSeries, HourlyWeatherSeries

START = datetime(2026, 10, 1, tzinfo=timezone.utc)


def _series(days: int, wind_shift: float = 0.0, emission_shift: float = 0.0,
            humidity: bool = False, start: datetime = START):
    times, pm25, pm10 = [], [], []
    temp, wind, wdir, blh, rh = [], [], [], [], []
    for h in range(days * 24):
        t = start + timedelta(hours=h)
        # Each weather variable gets its own slow (multi-day) component at a
        # distinct period. Without that, wind/BLH/temperature are all affine
        # functions of the same daily sin/cos pair — mutually collinear, so
        # individual coefficients are unidentified and a wind shift cannot
        # be priced. Real weather has synoptic-scale variation; so must
        # this fixture.
        w = (10.0 + 4.0 * math.sin(h / 24.0 * 2 * math.pi)
             + 2.5 * math.sin(h / (24.0 * 6.0) * 2 * math.pi + 0.7) + wind_shift)
        b = (900.0 + 350.0 * math.sin(h / 24.0 * 2 * math.pi + 1.0)
             + 150.0 * math.sin(h / (24.0 * 4.3) * 2 * math.pi + 0.3))
        tp = (22.0 + 4.0 * math.sin(h / 24.0 * 2 * math.pi + 2.0)
              + 3.0 * math.sin(h / (24.0 * 5.1) * 2 * math.pi + 1.2))
        humidity_v = 55.0 + 15.0 * math.sin(h / 24.0 * 2 * math.pi + 0.5)
        pm = 130.0 - 5.0 * w - 0.02 * b + emission_shift
        if humidity:
            pm += 0.3 * humidity_v
        times.append(t)
        pm25.append(round(pm, 3))
        pm10.append(round(pm * 1.6, 3))
        temp.append(tp)
        wind.append(w)
        # NB: direction must NOT rotate at exactly the daily frequency —
        # that would make it perfectly collinear with the daily wind cycle
        # (wind = a + b*sin(theta), direction_sin = sin(theta)) and the
        # design matrix singular. 7 deg/hour is a ~51 h rotation.
        wdir.append((h * 7) % 360)
        blh.append(b)
        rh.append(humidity_v if humidity else None)
    air = HourlyAirSeries(city="Delhi", times=times, pm2_5_ugm3=pm25, pm10_ugm3=pm10)
    wx = HourlyWeatherSeries(
        city="Delhi", times=times, temperature_c=temp, wind_speed_kmh=wind,
        wind_direction_deg=wdir, boundary_layer_height_m=blh,
        relative_humidity_pct=rh,
    )
    return air, wx


def test_deweathered_delta_recovers_the_emission_shift():
    base_air, base_wx = _series(days=20)
    model = fit_baseline(base_air, base_wx)
    assert model.r_squared > 0.99  # the truth is linear; the fit must find it

    # Wind drops by 4 km/h (weather effect +20) and emissions rise +50.
    per_air, per_wx = _series(days=10, wind_shift=-4.0, emission_shift=50.0,
                              start=START + timedelta(days=20))
    comp = compare_period(model, per_air, per_wx)
    assert comp.raw_delta_pm2_5 == pytest.approx(70.0, abs=2.0)
    assert comp.weather_effect_pm2_5 == pytest.approx(20.0, abs=2.0)
    assert comp.deweathered_delta_pm2_5 == pytest.approx(50.0, abs=2.0)
    # The pair is always returned together, with its window reference.
    assert comp.baseline_window["start"] and comp.period_window["end"]
    assert comp.n_baseline_hours == 20 * 24
    assert comp.n_period_hours == 10 * 24


def test_humidity_feature_used_when_the_series_carries_it():
    base_air, base_wx = _series(days=15, humidity=True)
    model = fit_baseline(base_air, base_wx)
    assert "relative_humidity_pct" in model.feature_names
    per_air, per_wx = _series(days=7, emission_shift=30.0, humidity=True,
                              start=START + timedelta(days=15))
    comp = compare_period(model, per_air, per_wx)
    assert comp.deweathered_delta_pm2_5 == pytest.approx(30.0, abs=2.0)


def test_humidity_absence_is_excluded_and_disclosed():
    base_air, base_wx = _series(days=10)  # humidity column all None
    model = fit_baseline(base_air, base_wx)
    assert "relative_humidity_pct" not in model.feature_names
    assert any("Relative humidity excluded" in c for c in model.caveats)
    assert any("CAMS" not in c or True for c in model.caveats)  # caveats exist


def test_insufficient_baseline_hours_refused():
    base_air, base_wx = _series(days=1)  # 24 h < the 48 h floor
    with pytest.raises(ValueError, match="aligned air/weather hours"):
        fit_baseline(base_air, base_wx)
