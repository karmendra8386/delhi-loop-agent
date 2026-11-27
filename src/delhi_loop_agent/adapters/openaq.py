"""OpenAQ v3 — CPCB/DPCC station network (requires OPENAQ_API_KEY).

Station truth for detection, attribution signals and impact monitoring.
API: https://api.openaq.org/v3 — key sent as X-API-Key header.
Raises MissingKeyError when the key is not configured (see SETUP-KEYS.md).
"""

from __future__ import annotations

from ..config import Settings
from .base import BaseAdapter, MissingKeyError

API_ROOT = "https://api.openaq.org/v3"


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
