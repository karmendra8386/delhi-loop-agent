"""Open-Meteo Air Quality API — CAMS model data (KEYLESS).

air-quality-api.open-meteo.com — hourly PM2.5 / PM10 / dust / US AQI.
This is modelled (CAMS) data, used for outlook and regional sequencing;
station truth comes from OpenAQ. The distinction is kept in `source`.
Verified keyless live on 2026-11-22 for Delhi + all four NCR cities.
"""

from __future__ import annotations

from datetime import datetime

from ..schemas import AirQualitySnapshot, City
from .base import BaseAdapter

AIR_QUALITY_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"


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
