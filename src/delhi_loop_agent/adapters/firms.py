"""NASA FIRMS — active fire detections (requires FIRMS_MAP_KEY).

Used for the stubble-burning signal: detection counts over Punjab/Haryana
combined with wind alignment. Area API returns CSV.
Free MAP_KEY: https://firms.modaps.eosdis.nasa.gov/api/ (see SETUP-KEYS.md).

Error handling (v2): FIRMS answers several failure modes with a 200 and
a non-CSV body (plain-text error strings), and range/key problems with
a 400 whose body is also plain text. `parse_firms_csv` therefore
distinguishes, loudly:
  * empty body            -> FeedParseError (a feed failure, NOT zero fires)
  * non-CSV body          -> FeedParseError carrying the body's first
                             bytes (error text / HTML error page)
  * header-only CSV       -> a valid answer: 0 detections
  * rows with unparseable coordinates -> skipped and COUNTED in
    FireSummary.invalid_rows, never silently dropped
Only rows that parse as detections are counted as detections.
"""

from __future__ import annotations

import csv
import io
import math
from datetime import datetime, timedelta, timezone

from ..config import Settings
from ..schemas import FireSummary
from .base import BaseAdapter, FeedParseError, MissingKeyError

API_ROOT = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"
# Punjab + Haryana bounding box: west,south,east,north
PUNJAB_HARYANA_BBOX = "73.8,28.0,77.6,32.6"

# Columns the VIIRS area CSV always carries; an error body never does.
EXPECTED_COLUMNS = ("latitude", "longitude", "acq_date")


def parse_firms_csv(text: str) -> tuple[int, int]:
    """Parse a FIRMS area-CSV body -> (detection_count, invalid_rows).

    Raises FeedParseError for an empty body or a body that is not the
    expected CSV (FIRMS error text, an HTML error page, a truncated
    header) — those are feed failures, not zero-fire answers.
    """
    body = (text or "").strip().lstrip("\ufeff")
    if not body:
        raise FeedParseError(
            "FIRMS returned an empty body — treated as a feed error, "
            "not as zero fire detections."
        )
    first_line = body.splitlines()[0].strip().lower()
    if not all(col in first_line for col in EXPECTED_COLUMNS):
        raise FeedParseError(
            "FIRMS returned a non-CSV body (error response, not fire "
            f"data); first bytes: {body[:200]!r}"
        )
    rows = list(csv.DictReader(io.StringIO(body)))
    count = 0
    invalid = 0
    for row in rows:
        try:
            lat = float(row.get("latitude"))  # type: ignore[arg-type]
            lon = float(row.get("longitude"))  # type: ignore[arg-type]
            if not (math.isfinite(lat) and math.isfinite(lon)):
                raise ValueError("non-finite coordinate")
        except (TypeError, ValueError):
            invalid += 1
            continue
        count += 1
    return count, invalid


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
        text = self.get_text(url)
        raw_path = self.persist_raw("fires_punjab_haryana", {"csv": text})
        count, invalid = parse_firms_csv(text)
        now = datetime.now(timezone.utc)
        note = None
        if invalid:
            note = (f"{invalid} FIRMS row(s) had unparseable coordinates "
                    "and were excluded from the detection count.")
        return FireSummary(
            region="Punjab+Haryana",
            window_start=now - timedelta(days=days),
            window_end=now,
            detection_count=count,
            invalid_rows=invalid,
            validation_note=note,
            raw_ref=str(raw_path),
        )
