"""CPCB-style AQI from PM concentrations.

CPCB's National AQI is defined on 24-hour average concentrations with
piecewise-linear sub-indices. Breakpoint tables below are the published
CPCB values for PM2.5 and PM10 (24-h averages, µg/m³):

    PM2.5: 0–30 / 31–60 / 61–90 / 91–120 / 121–250 / 251–380
    PM10:  0–50 / 51–100 / 101–200 / 201–300 / 301–400 / 401–500
    AQI:   0–50 / 51–100 / 101–200 / 201–300 / 301–400 / 401–500

Above the top breakpoint the sub-index is capped at 500. The overall AQI
is the maximum sub-index across pollutants (PM2.5 and PM10 here — the two
the CAMS grid carries reliably).

Bands: Good 0–50 · Satisfactory 51–100 · Moderate 101–200 · Poor 201–300 ·
Very Poor 301–400 · Severe 401–500.

GRAP stages (CAQM): Stage I at Poor (201–300), Stage II at Very Poor
(301–400), Stage III at Severe 401–450, Stage IV above 450 ("Severe+").
"""

from __future__ import annotations

# (conc_low, conc_high, aqi_low, aqi_high)
PM25_BREAKPOINTS = [
    (0, 30, 0, 50),
    (31, 60, 51, 100),
    (61, 90, 101, 200),
    (91, 120, 201, 300),
    (121, 250, 301, 400),
    (251, 380, 401, 500),
]

PM10_BREAKPOINTS = [
    (0, 50, 0, 50),
    (51, 100, 51, 100),
    (101, 200, 101, 200),
    (201, 300, 201, 300),
    (301, 400, 301, 400),
    (401, 500, 401, 500),
]

BANDS = [
    (50, "Good"),
    (100, "Satisfactory"),
    (200, "Moderate"),
    (300, "Poor"),
    (400, "Very Poor"),
    (500, "Severe"),
]


def sub_index(concentration: float, breakpoints: list[tuple]) -> float:
    """Piecewise-linear CPCB sub-index for one pollutant."""
    if concentration <= 0:
        return 0.0
    for c_lo, c_hi, a_lo, a_hi in breakpoints:
        if concentration <= c_hi:
            return a_lo + (a_hi - a_lo) * (concentration - c_lo) / (c_hi - c_lo)
    return 500.0  # capped, per CPCB convention


def cpcb_aqi(pm2_5_24h: float | None, pm10_24h: float | None) -> float | None:
    """Overall CPCB-style AQI = max sub-index; None if no pollutant present."""
    subs = []
    if pm2_5_24h is not None:
        subs.append(sub_index(pm2_5_24h, PM25_BREAKPOINTS))
    if pm10_24h is not None:
        subs.append(sub_index(pm10_24h, PM10_BREAKPOINTS))
    if not subs:
        return None
    return max(subs)


def aqi_band(aqi: float) -> str:
    for ceiling, name in BANDS:
        if aqi <= ceiling:
            return name
    return "Severe"


def grap_stage(aqi: float) -> int | None:
    """GRAP stage implied by a CPCB AQI value; None below the Poor band."""
    if aqi > 450:
        return 4
    if aqi >= 401:
        return 3
    if aqi >= 301:
        return 2
    if aqi >= 201:
        return 1
    return None
