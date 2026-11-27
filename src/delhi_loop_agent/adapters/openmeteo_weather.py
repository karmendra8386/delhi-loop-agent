"""Open-Meteo weather (KEYLESS) — api.open-meteo.com.

Provides temperature, wind speed/direction, precipitation, and hourly
boundary-layer height — the deweathering inputs and the amplifier context.
Verified keyless live on 2026-11-22.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from ..schemas import City, HourlyWeatherSeries, WeatherSnapshot
from .base import BaseAdapter

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"

HOURLY_VARS = (
    "temperature_2m,wind_speed_10m,wind_direction_10m,boundary_layer_height,"
    "relative_humidity_2m"
)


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

    def _parse_hourly(self, city: City, payload: dict, label: str) -> HourlyWeatherSeries:
        raw_path = self.persist_raw(label, payload)
        hourly = payload.get("hourly", {})
        times = [datetime.fromisoformat(str(t)) for t in hourly.get("time", [])]

        def col(name: str) -> list:
            values = hourly.get(name, [])
            return list(values) + [None] * (len(times) - len(values))

        return HourlyWeatherSeries(
            city=city.name,
            times=times,
            temperature_c=col("temperature_2m"),
            wind_speed_kmh=col("wind_speed_10m"),
            wind_direction_deg=col("wind_direction_10m"),
            boundary_layer_height_m=col("boundary_layer_height"),
            relative_humidity_pct=col("relative_humidity_2m"),
            raw_ref=str(raw_path),
        )

    def fetch_hourly(self, city: City, past_days: int = 3) -> HourlyWeatherSeries:
        payload = self.get_json(
            FORECAST_URL,
            params={
                "latitude": city.latitude,
                "longitude": city.longitude,
                "hourly": HOURLY_VARS,
                "past_days": past_days,
                "forecast_days": 1,
                "timezone": "UTC",
            },
        )
        return self._parse_hourly(city, payload, f"wx_hourly_{city.name.lower()}")

    def fetch_archive(self, city: City, start: date, end: date) -> HourlyWeatherSeries:
        """Historical hourly weather from the Open-Meteo archive (replay path)."""
        payload = self.get_json(
            ARCHIVE_URL,
            params={
                "latitude": city.latitude,
                "longitude": city.longitude,
                "hourly": HOURLY_VARS,
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "timezone": "UTC",
            },
        )
        label = f"wx_archive_{city.name.lower()}_{start.isoformat()}_{end.isoformat()}"
        return self._parse_hourly(city, payload, label)
