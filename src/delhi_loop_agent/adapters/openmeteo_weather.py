"""Open-Meteo weather (KEYLESS) — api.open-meteo.com.

Provides temperature, wind speed/direction, precipitation, and hourly
boundary-layer height — the deweathering inputs and the amplifier context.
Verified keyless live on 2026-11-22.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..schemas import City, WeatherSnapshot
from .base import BaseAdapter

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


class OpenMeteoWeatherAdapter(BaseAdapter):
    name = "openmeteo_weather"

    def fetch_current(self, city: City) -> WeatherSnapshot:
        payload = self.get_json(
            FORECAST_URL,
            params={
                "latitude": city.latitude,
                "longitude": city.longitude,
                "current": "temperature_2m,wind_speed_10m,wind_direction_10m,precipitation",
                "hourly": "boundary_layer_height",
                "forecast_days": 1,
                "timezone": "UTC",
            },
        )
        raw_path = self.persist_raw(f"weather_{city.name.lower()}", payload)

        current = payload.get("current", {})
        observed = current.get("time") or datetime.now(timezone.utc).isoformat()

        blh = None
        hourly = payload.get("hourly", {})
        times = hourly.get("time", [])
        heights = hourly.get("boundary_layer_height", [])
        hour_key = str(observed)[:13]  # YYYY-MM-DDTHH
        for t, h in zip(times, heights):
            if str(t)[:13] == hour_key:
                blh = h
                break

        return WeatherSnapshot(
            city=city.name,
            observed_at=datetime.fromisoformat(str(observed)),
            temperature_c=current.get("temperature_2m"),
            wind_speed_kmh=current.get("wind_speed_10m"),
            wind_direction_deg=current.get("wind_direction_10m"),
            precipitation_mm=current.get("precipitation"),
            boundary_layer_height_m=blh,
            raw_ref=str(raw_path),
        )
