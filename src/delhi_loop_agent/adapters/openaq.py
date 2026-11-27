"""OpenAQ v3 — CPCB/DPCC station network (requires OPENAQ_API_KEY).

Station truth for detection, attribution signals and impact monitoring.
API: https://api.openaq.org/v3 — key sent as X-API-Key header.
Raises MissingKeyError when the key is not configured (see SETUP-KEYS.md).

Station series (fetch_station_series): the locations list mixes live
stations with long-dead ones, and a location can carry several sensors
for one parameter — legacy (low-id) sensors whose data ended years ago
alongside the current feed (high-id). Selection therefore filters on
`datetimeLast` recency, prefers CPCB/DPCC providers, and for each
parameter tries candidate sensors newest-first until one returns rows
for the window. SO2 sometimes only has a live sensor reporting ppb;
those values are converted to µg/m³ at 2.62 µg/m³ per ppb (25 °C, 1 atm)
so series are always in µg/m³.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..config import Settings
from ..schemas import HourlyAirSeries
from .base import BaseAdapter, MissingKeyError

API_ROOT = "https://api.openaq.org/v3"

STATION_RADIUS_M = 25000
STATION_WINDOW_HOURS = 72
MAX_STATIONS = 12
RECENT_WITHIN_HOURS = 48
GOV_PROVIDERS = ("CPCB", "DPCC")
SO2_PPB_TO_UGM3 = 2.62  # µg/m³ per ppb at 25 °C, 1 atm


def _parse_utc(ts: str | None) -> datetime | None:
    """ISO timestamp -> naive UTC datetime (the series convention here)."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _location_last(loc: dict) -> datetime | None:
    return _parse_utc((loc.get("datetimeLast") or {}).get("utc"))


def _has_sensor(loc: dict, parameter: str) -> bool:
    return any(
        (s.get("parameter") or {}).get("name") == parameter
        for s in loc.get("sensors", [])
    )


def select_stations(locations: list[dict], max_stations: int = MAX_STATIONS,
                    now: datetime | None = None) -> list[dict]:
    """Pick the stations worth pulling series for: fixed (not mobile),
    carrying a PM2.5 sensor, and reporting within RECENT_WITHIN_HOURS.
    CPCB/DPCC providers first, then most-recent first. Capped."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    cutoff = now - timedelta(hours=RECENT_WITHIN_HOURS)
    keep: list[dict] = []
    for loc in locations:
        if loc.get("isMobile"):
            continue
        if not _has_sensor(loc, "pm25"):
            continue
        last = _location_last(loc)
        if last is None or last < cutoff:
            continue
        keep.append(loc)

    def sort_key(loc: dict):
        provider = (loc.get("provider") or {}).get("name") or ""
        gov = 0 if provider.upper() in GOV_PROVIDERS else 1
        last = _location_last(loc) or datetime.min
        return (gov, -last.timestamp())

    keep.sort(key=sort_key)
    return keep[:max_stations]


class OpenAQAdapter(BaseAdapter):
    name = "openaq"
    requires_key = "OPENAQ_API_KEY"

    def __init__(self, settings: Settings):
        super().__init__(settings.data_dir)
        self._key = settings.openaq_api_key

    def _headers(self) -> dict[str, str]:
        if not self._key:
            raise MissingKeyError(
                "OPENAQ_API_KEY is not set — see SETUP-KEYS.md (free key from openaq.org)"
            )
        return {"X-API-Key": self._key}

    def list_locations(self, latitude: float, longitude: float, radius_m: int = 25000) -> dict:
        payload = self.get_json(
            f"{API_ROOT}/locations",
            params={"coordinates": f"{latitude},{longitude}", "radius": radius_m, "limit": 100},
            headers=self._headers(),
        )
        self.persist_raw("locations_delhi", payload)
        return payload

    # ------------------------------------------------------------ series

    def _parameter_hours(self, loc: dict, parameter: str,
                         date_from: str, date_to: str,
                         headers: dict[str, str]) -> tuple[dict[datetime, float], dict | None]:
        """Hourly values for one parameter at one location.

        Candidate sensors are tried newest-first (highest id = current
        feed); the first with rows in the window wins. Values are keyed
        by naive-UTC hour and always in µg/m³ (ppb SO2 converted).
        Returns (values, winning raw payload) — ({}, None) if no
        candidate sensor has data in the window.
        """
        candidates = [
            s for s in loc.get("sensors", [])
            if (s.get("parameter") or {}).get("name") == parameter
        ]
        candidates.sort(key=lambda s: s.get("id", 0), reverse=True)
        for sensor in candidates[:2]:
            payload = self.get_json(
                f"{API_ROOT}/sensors/{sensor['id']}/hours",
                params={"datetime_from": date_from, "datetime_to": date_to,
                        "limit": 500},
                headers=headers,
            )
            rows = payload.get("results", [])
            if not rows:
                continue
            units = ((rows[0].get("parameter") or {}).get("units") or "").lower()
            factor = 1.0
            if parameter == "so2" and "ppb" in units:
                factor = SO2_PPB_TO_UGM3
            values: dict[datetime, float] = {}
            for row in rows:
                when = _parse_utc(
                    ((row.get("period") or {}).get("datetimeFrom") or {}).get("utc"))
                value = row.get("value")
                if when is not None and value is not None:
                    values[when] = float(value) * factor
            if values:
                return values, payload
        return {}, None

    def fetch_station_series(self, latitude: float, longitude: float,
                             radius_m: int = STATION_RADIUS_M,
                             hours: int = STATION_WINDOW_HOURS,
                             max_stations: int = MAX_STATIONS) -> list[HourlyAirSeries]:
        """Hourly PM2.5 (+ SO2 where available) series for live Delhi
        CPCB/DPCC stations near a point. Raises MissingKeyError when the
        key is not configured; returns [] when no live station has data.
        """
        headers = self._headers()
        locations = self.list_locations(latitude, longitude, radius_m=radius_m)
        selected = select_stations(locations.get("results", []), max_stations)
        now = datetime.now(timezone.utc)
        date_from = (now - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        date_to = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        series: list[HourlyAirSeries] = []
        for loc in selected:
            pm25, pm25_raw = self._parameter_hours(loc, "pm25", date_from, date_to, headers)
            if not pm25:
                continue  # location looked live but its PM2.5 feed is empty
            so2, so2_raw = self._parameter_hours(loc, "so2", date_from, date_to, headers)
            times = sorted(set(pm25) | set(so2))
            raw_path = self.persist_raw(
                f"station_series_{loc.get('id')}",
                {"location": loc, "pm25_hours": pm25_raw, "so2_hours": so2_raw},
            )
            series.append(HourlyAirSeries(
                city=str(loc.get("name") or f"openaq-{loc.get('id')}"),
                times=times,
                pm2_5_ugm3=[pm25.get(t) for t in times],
                so2_ugm3=[so2.get(t) for t in times],
                source="openaq",
                raw_ref=str(raw_path),
            ))
        return series
