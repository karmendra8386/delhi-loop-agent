"""WAQI (aqicn.org) — station cross-check / gap filling (requires WAQI_TOKEN).

Free token: https://aqicn.org/data-platform/token/ (see SETUP-KEYS.md).
Raises MissingKeyError when the token is not configured.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..config import Settings
from ..schemas import City, StationReading
from .base import BaseAdapter, MissingKeyError

API_ROOT = "https://api.waqi.info/feed"


class WaqiAdapter(BaseAdapter):
    name = "waqi"
    requires_key = "WAQI_TOKEN"

    def __init__(self, settings: Settings):
        super().__init__(settings.data_dir)
        self._token = settings.waqi_token

    def fetch_city(self, city: City) -> StationReading:
        if not self._token:
            raise MissingKeyError(
                "WAQI_TOKEN is not set — see SETUP-KEYS.md (free token from aqicn.org)"
            )
        payload = self.get_json(
            f"{API_ROOT}/geo:{city.latitude};{city.longitude}/",
            params={"token": self._token},
        )
        raw_path = self.persist_raw(f"waqi_{city.name.lower()}", payload)
        iaqi = (payload.get("data") or {}).get("iaqi") or {}
        return StationReading(
            station=f"waqi-nearest-{city.name.lower()}",
            city=city.name,
            observed_at=datetime.now(timezone.utc),
            pm2_5_ugm3=(iaqi.get("pm25") or {}).get("v"),
            pm10_ugm3=(iaqi.get("pm10") or {}).get("v"),
            no2_ugm3=(iaqi.get("no2") or {}).get("v"),
            so2_ugm3=(iaqi.get("so2") or {}).get("v"),
            source="waqi",
            raw_ref=str(raw_path),
        )
