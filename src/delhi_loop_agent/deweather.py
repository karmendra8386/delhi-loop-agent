"""Deweathering — meteorological normalisation, demo scale.

Method: the published standard for evaluating interventions (ULEZ,
lockdown studies) is Grange & Carslaw (2019): fit a model of pollutant
concentration on meteorological variables over a baseline window, then
ask what concentrations the *period* weather would have produced. The
difference between the period's weather-predicted mean and the
baseline's weather-predicted mean is the weather's share of the change;
removing it from the raw change leaves the deweathered delta.

This implementation is the demo-scale version of that method: ordinary
least squares on the weather features (wind speed, wind direction as
sin/cos, boundary-layer height, temperature, and relative humidity when
the series carries it), fit on the baseline window. It is deliberately
plain — linear, inspectable, no ML library — and it ALWAYS returns the
raw delta beside the deweathered delta, with the fit's R² and the
caveats attached. A weak fit (low R²) is reported, not hidden: the
deweathered number is only as good as the model, and the record says so.

Pure Python (normal equations + Gaussian elimination): the project has
no numpy/sklearn dependency and the <15-minute clean-clone promise is
worth more than a heavier stack for a five-feature regression.
"""

from __future__ import annotations

import math
from datetime import datetime

from pydantic import BaseModel, Field

from .schemas import DeweatherComparison, HourlyAirSeries, HourlyWeatherSeries

MIN_FIT_HOURS = 48  # two days of aligned hours is the floor for a fit we will quote
HUMIDITY_MIN_COVERAGE = 0.9  # use RH only if >=90% of aligned rows carry it

CAMS_CAVEAT = (
    "Series source is CAMS modelled grid data (Open-Meteo air quality), "
    "not CPCB station measurements; absolute levels are modelled, so "
    "deltas are indicative, not station truth."
)
LINEAR_CAVEAT = (
    "Demo-scale linear (OLS) normalisation after Grange & Carslaw "
    "(2019); the published method uses boosted trees. Treat the "
    "deweathered delta as an estimate whose quality is bounded by the "
    "reported R²."
)


class DeweatherModel(BaseModel):
    """A fitted baseline-window weather model for one city's PM2.5."""

    city: str
    feature_names: list[str]
    coefficients: list[float]  # aligned with feature_names; intercept first
    n_fit_hours: int
    r_squared: float
    baseline_observed_mean: float
    baseline_predicted_mean: float
    baseline_window: dict  # {"start": iso, "end": iso}
    caveats: list[str] = Field(default_factory=list)


def _aligned_rows(
    air: HourlyAirSeries, wx: HourlyWeatherSeries
) -> list[tuple[datetime, float, dict]]:
    """(time, pm2_5, weather dict) for hours present in both series with a
    PM2.5 value and the core weather variables present."""
    wx_by_time = {t: i for i, t in enumerate(wx.times)}

    def at(series: list, i: int):
        return series[i] if i < len(series) else None

    rows = []
    for t, pm in zip(air.times, air.pm2_5_ugm3):
        if pm is None or t not in wx_by_time:
            continue
        i = wx_by_time[t]
        w = {
            "wind_speed_kmh": at(wx.wind_speed_kmh, i),
            "wind_direction_deg": at(wx.wind_direction_deg, i),
            "boundary_layer_height_m": at(wx.boundary_layer_height_m, i),
            "temperature_c": at(wx.temperature_c, i),
            "relative_humidity_pct": at(wx.relative_humidity_pct, i),
        }
        if any(w[k] is None for k in (
            "wind_speed_kmh", "wind_direction_deg",
            "boundary_layer_height_m", "temperature_c",
        )):
            continue
        rows.append((t, float(pm), w))
    return rows


def _feature_names(rows: list[tuple[datetime, float, dict]]) -> tuple[list[str], list[str]]:
    names = [
        "intercept",
        "wind_speed_kmh",
        "wind_direction_sin",
        "wind_direction_cos",
        "boundary_layer_height_km",
        "temperature_c",
    ]
    caveats: list[str] = []
    with_rh = sum(1 for _, _, w in rows if w["relative_humidity_pct"] is not None)
    if rows and with_rh / len(rows) >= HUMIDITY_MIN_COVERAGE:
        names.append("relative_humidity_pct")
    else:
        caveats.append(
            "Relative humidity excluded from the normalisation features: "
            "the weather series does not carry it for enough aligned hours "
            f"({with_rh}/{len(rows)})."
        )
    return names, caveats


def _vector(names: list[str], w: dict) -> list[float]:
    rad = math.radians(w["wind_direction_deg"])
    base = {
        "intercept": 1.0,
        "wind_speed_kmh": float(w["wind_speed_kmh"]),
        "wind_direction_sin": math.sin(rad),
        "wind_direction_cos": math.cos(rad),
        "boundary_layer_height_km": float(w["boundary_layer_height_m"]) / 1000.0,
        "temperature_c": float(w["temperature_c"]),
        "relative_humidity_pct": float(w["relative_humidity_pct"] or 0.0),
    }
    return [base[n] for n in names]


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting; tiny ridge term for
    stability on near-collinear weather features."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for i in range(n):
        m[i][i] += 1e-9
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-12:
            raise ValueError("Weather design matrix is singular — cannot fit.")
        m[col], m[piv] = m[piv], m[col]
        for r in range(col + 1, n):
            factor = m[r][col] / m[col][col]
            for c in range(col, n + 1):
                m[r][c] -= factor * m[col][c]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        s = m[i][n] - sum(m[i][j] * x[j] for j in range(i + 1, n))
        x[i] = s / m[i][i]
    return x


def fit_baseline(
    air: HourlyAirSeries, wx: HourlyWeatherSeries
) -> DeweatherModel:
    """Fit the weather model on a baseline window (the 'before' period)."""
    rows = _aligned_rows(air, wx)
    if len(rows) < MIN_FIT_HOURS:
        raise ValueError(
            f"Only {len(rows)} aligned air/weather hours in the baseline "
            f"window; {MIN_FIT_HOURS} are required before a deweathered "
            "delta may be quoted."
        )
    names, caveats = _feature_names(rows)
    if "relative_humidity_pct" in names:
        rows = [r for r in rows if r[2]["relative_humidity_pct"] is not None]
    xs = [_vector(names, w) for _, _, w in rows]
    ys = [pm for _, pm, _ in rows]
    k = len(names)
    xtx = [[sum(x[i] * x[j] for x in xs) for j in range(k)] for i in range(k)]
    xty = [sum(x[i] * y for x, y in zip(xs, ys)) for i in range(k)]
    coef = _solve(xtx, xty)

    preds = [sum(c * v for c, v in zip(coef, x)) for x in xs]
    obs_mean = sum(ys) / len(ys)
    ss_res = sum((y - p) ** 2 for y, p in zip(ys, preds))
    ss_tot = sum((y - obs_mean) ** 2 for y in ys)
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
    caveats = caveats + [LINEAR_CAVEAT]
    if air.source == "open-meteo-cams":
        caveats.append(CAMS_CAVEAT)
    return DeweatherModel(
        city=air.city,
        feature_names=names,
        coefficients=coef,
        n_fit_hours=len(rows),
        r_squared=round(r2, 4),
        baseline_observed_mean=round(obs_mean, 3),
        baseline_predicted_mean=round(sum(preds) / len(preds), 3),
        baseline_window={
            "start": rows[0][0].isoformat(),
            "end": rows[-1][0].isoformat(),
        },
        caveats=caveats,
    )


def predict(model: DeweatherModel, w: dict) -> float:
    return sum(
        c * v for c, v in zip(model.coefficients, _vector(model.feature_names, w))
    )


def compare_period(
    model: DeweatherModel,
    period_air: HourlyAirSeries,
    period_wx: HourlyWeatherSeries,
    raw_refs: list[str] | None = None,
) -> DeweatherComparison:
    """Compare a later period against the fitted baseline.

    Returns the pair — raw delta and deweathered delta — always. The
    deweathered period mean is what the period would have averaged under
    baseline-typical weather, per the fitted model.
    """
    rows = _aligned_rows(period_air, period_wx)
    if "relative_humidity_pct" in model.feature_names:
        rows = [r for r in rows if r[2]["relative_humidity_pct"] is not None]
    if len(rows) < 24:
        raise ValueError(
            f"Only {len(rows)} aligned air/weather hours in the comparison "
            "period; 24 are required for a quoted delta."
        )
    observed = [pm for _, pm, _ in rows]
    predicted = [predict(model, w) for _, _, w in rows]
    period_obs = sum(observed) / len(observed)
    period_pred = sum(predicted) / len(predicted)
    weather_effect = period_pred - model.baseline_predicted_mean
    raw_delta = period_obs - model.baseline_observed_mean
    refs = list(raw_refs or [])
    for ref in (period_air.raw_ref, period_wx.raw_ref):
        if ref and ref not in refs:
            refs.append(ref)
    return DeweatherComparison(
        city=period_air.city,
        baseline_window=model.baseline_window,
        period_window={
            "start": rows[0][0].isoformat(),
            "end": rows[-1][0].isoformat(),
        },
        n_baseline_hours=model.n_fit_hours,
        n_period_hours=len(rows),
        baseline_observed_mean_pm2_5=round(model.baseline_observed_mean, 2),
        period_observed_mean_pm2_5=round(period_obs, 2),
        baseline_predicted_mean_pm2_5=round(model.baseline_predicted_mean, 2),
        period_predicted_mean_pm2_5=round(period_pred, 2),
        weather_effect_pm2_5=round(weather_effect, 2),
        raw_delta_pm2_5=round(raw_delta, 2),
        deweathered_delta_pm2_5=round(raw_delta - weather_effect, 2),
        deweathered_period_mean_pm2_5=round(period_obs - weather_effect, 2),
        model_r_squared=model.r_squared,
        features_used=list(model.feature_names),
        caveats=list(model.caveats),
        raw_refs=refs,
        claim_scope="aggregate_only",
        aggregate_change_statement=(
            f"Aggregate PM2.5 across the Delhi CAMS grid changed by "
            f"{raw_delta - weather_effect:+.2f} µg/m³ on a deweathered "
            f"basis (raw change {raw_delta:+.2f} µg/m³, of which the "
            f"fitted weather model attributes {weather_effect:+.2f} "
            f"µg/m³ to meteorology) between the baseline and period "
            f"windows. This is a city-wide aggregate change; it is not, "
            f"by itself, evidence that any individual measure worked."
        ),
        measure_attribution="not_established",
    )


def deweathered_series(
    model: DeweatherModel, air: HourlyAirSeries, wx: HourlyWeatherSeries
) -> HourlyAirSeries:
    """The series with the weather's modelled share removed hour by hour:
    normalised(t) = observed(t) - predicted(weather(t)) + baseline
    predicted mean. Hours without aligned weather keep their observed
    value. Used for episode accounting (duration vs expectation). PM10 is
    carried through unadjusted — the model is a PM2.5 model."""
    wx_by_time = {t: i for i, t in enumerate(wx.times)}

    def at(series: list, i: int):
        return series[i] if i < len(series) else None

    adjusted: list[float | None] = []
    for t, pm in zip(air.times, air.pm2_5_ugm3):
        if pm is None or t not in wx_by_time:
            adjusted.append(pm)
            continue
        i = wx_by_time[t]
        w = {
            "wind_speed_kmh": at(wx.wind_speed_kmh, i),
            "wind_direction_deg": at(wx.wind_direction_deg, i),
            "boundary_layer_height_m": at(wx.boundary_layer_height_m, i),
            "temperature_c": at(wx.temperature_c, i),
            "relative_humidity_pct": at(wx.relative_humidity_pct, i),
        }
        required = ["wind_speed_kmh", "wind_direction_deg",
                    "boundary_layer_height_m", "temperature_c"]
        if "relative_humidity_pct" in model.feature_names:
            required.append("relative_humidity_pct")
        if any(w[k] is None for k in required):
            adjusted.append(pm)
            continue
        adjusted.append(pm - predict(model, w) + model.baseline_predicted_mean)
    return air.model_copy(update={"pm2_5_ugm3": adjusted})
