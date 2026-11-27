"""Open-Meteo Air Quality API — CAMS model data (KEYLESS).

air-quality-api.open-meteo.com — hourly PM2.5 / PM10 / dust / US AQI.
This is modelled (CAMS) data, used for outlook and regional sequencing;
station truth comes from OpenAQ. The distinction is kept in `source`.
Verified keyless live on 2026-11-22 for Delhi + all four NCR cities.
"""

from __future__ import annotations

from datetime import date, datetime

from ..schemas import AirQualitySnapshot, City, HourlyAirSeries
from .base import BaseAdapter

AIR_QUALITY_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"

HOURLY_VARS = "pm2_5,pm10,nitrogen_dioxide,sulphur_dioxide,dust,us_aqi"


class OpenMeteoAirAdapter(BaseAdapter):
    name = "openmeteo_air"

    def fetch_current(self, city: City) -> AirQualitySnapshot:
        payload = self.get_json(
            AIR_QUALITY_URL,
            params={
                "latitude": city.latitude,
                "longitude": city.longitude,
                "current": "pm2_5,pm10,dust,us_aqi",
                "timezone": "UTC",
            },
        )
        raw_path = self.persist_raw(f"air_{city.name.lower()}", payload)
        current = payload.get("current", {})
        return AirQualitySnapshot(
            city=city.name,
            observed_at=datetime.fromisoformat(str(current.get("time"))),
            pm2_5_ugm3=current.get("pm2_5"),
            pm10_ugm3=current.get("pm10"),
            dust_ugm3=current.get("dust"),
            us_aqi=current.get("us_aqi"),
            raw_ref=str(raw_path),
        )

    def _parse_hourly(self, city: City, payload: dict, label: str) -> HourlyAirSeries:
        raw_path = self.persist_raw(label, payload)
        hourly = payload.get("hourly", {})
        times = [datetime.fromisoformat(str(t)) for t in hourly.get("time", [])]

        def col(name: str) -> list:
            values = hourly.get(name, [])
            return list(values) + [None] * (len(times) - len(values))

        return HourlyAirSeries(
            city=city.name,
            times=times,
            pm2_5_ugm3=col("pm2_5"),
            pm10_ugm3=col("pm10"),
            no2_ugm3=col("nitrogen_dioxide"),
            so2_ugm3=col("sulphur_dioxide"),
            dust_ugm3=col("dust"),
            us_aqi=col("us_aqi"),
            raw_ref=str(raw_path),
        )

    def fetch_hourly(self, city: City, past_days: int = 3) -> HourlyAirSeries:
        """Recent hourly series (forecast API window) for one city."""
        payload = self.get_json(
            AIR_QUALITY_URL,
            params={
                "latitude": city.latitude,
                "longitude": city.longitude,
                "hourly": HOURLY_VARS,
                "past_days": past_days,
                "forecast_days": 1,
                "timezone": "UTC",
            },
        )
        return self._parse_hourly(city, payload, f"air_hourly_{city.name.lower()}")

    def fetch_range(self, city: City, start: date, end: date) -> HourlyAirSeries:
        """Historical hourly series for an explicit date range (replay path).

        The air-quality API serves CAMS history for past date ranges via
        start_date/end_date on the same endpoint.
        """
        payload = self.get_json(
            AIR_QUALITY_URL,
            params={
                "latitude": city.latitude,
                "longitude": city.longitude,
                "hourly": HOURLY_VARS,
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "timezone": "UTC",
            },
        )
        label = f"air_range_{city.name.lower()}_{start.isoformat()}_{end.isoformat()}"
        return self._parse_hourly(city, payload, label)
