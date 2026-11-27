"""NASA FIRMS — active fire detections (requires FIRMS_MAP_KEY).

Used for the stubble-burning signal: detection counts over Punjab/Haryana
combined with wind alignment. Area API returns CSV.
Free MAP_KEY: https://firms.modaps.eosdis.nasa.gov/api/ (see SETUP-KEYS.md).
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

from ..config import Settings
from ..schemas import FireSummary
from .base import BaseAdapter, MissingKeyError, make_client

API_ROOT = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"
# Punjab + Haryana bounding box: west,south,east,north
PUNJAB_HARYANA_BBOX = "73.8,28.0,77.6,32.6"


class FirmsAdapter(BaseAdapter):
    name = "firms"
    requires_key = "FIRMS_MAP_KEY"

    def __init__(self, settings: Settings):
        super().__init__(settings.data_dir)
        self._key = settings.firms_map_key

    def fetch_fire_counts(self, days: int = 1) -> FireSummary:
        if not self._key:
            raise MissingKeyError(
                "FIRMS_MAP_KEY is not set — see SETUP-KEYS.md (free key from NASA FIRMS)"
            )
        url = f"{API_ROOT}/{self._key}/VIIRS_SNPP_NRT/{PUNJAB_HARYANA_BBOX}/{days}"
        with make_client(self.timeout_s) as client:
            resp = client.get(url)
            resp.raise_for_status()
            text = resp.text
        raw_path = self.persist_raw("fires_punjab_haryana", {"csv": text})
        rows = list(csv.DictReader(io.StringIO(text)))
        now = datetime.now(timezone.utc)
        return FireSummary(
            region="Punjab+Haryana",
            window_start=now,
            window_end=now,
            detection_count=len(rows),
            raw_ref=str(raw_path),
        )
