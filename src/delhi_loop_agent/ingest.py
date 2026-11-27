"""Ingestion run: pull every configured feed for Delhi + NCR, persist raw
payloads under data/, and return typed snapshots plus per-feed status.

Keyless feeds (Open-Meteo weather + CAMS air quality) always run. Keyed
feeds (OpenAQ, FIRMS, WAQI) report `unconfigured` when their key is absent
instead of failing the run — and never fabricate data.
"""

from __future__ import annotations

from .adapters.base import MissingKeyError
from .adapters.firms import FirmsAdapter
from .adapters.openaq import OpenAQAdapter
from .adapters.openmeteo_air import OpenMeteoAirAdapter
from .adapters.openmeteo_weather import OpenMeteoWeatherAdapter
from .adapters.waqi import WaqiAdapter
from .config import Settings
from .schemas import NCR_CITIES


def run_ingest(settings: Settings) -> dict:
    weather = OpenMeteoWeatherAdapter(settings.data_dir)
    air = OpenMeteoAirAdapter(settings.data_dir)

    result: dict = {"weather": [], "air_quality": [], "feeds": {}}

    for city in NCR_CITIES:
        result["weather"].append(weather.fetch_current(city).model_dump(mode="json"))
        result["air_quality"].append(air.fetch_current(city).model_dump(mode="json"))
    result["feeds"]["openmeteo_weather"] = "ok (keyless)"
    result["feeds"]["openmeteo_air_cams"] = "ok (keyless)"

    delhi = NCR_CITIES[0]
    try:
        locs = OpenAQAdapter(settings).list_locations(delhi.latitude, delhi.longitude)
        result["feeds"]["openaq"] = f"ok — {len(locs.get('results', []))} locations near Delhi"
    except MissingKeyError:
        result["feeds"]["openaq"] = "unconfigured — OPENAQ_API_KEY missing (see SETUP-KEYS.md)"

    try:
        fires = FirmsAdapter(settings).fetch_fire_counts(days=1)
        result["feeds"]["firms"] = f"ok — {fires.detection_count} detections, Punjab+Haryana, 24h"
        result["fires"] = fires.model_dump(mode="json")
    except MissingKeyError:
        result["feeds"]["firms"] = "unconfigured — FIRMS_MAP_KEY missing (see SETUP-KEYS.md)"

    try:
        reading = WaqiAdapter(settings).fetch_city(delhi)
        result["feeds"]["waqi"] = "ok"
        result["waqi_delhi"] = reading.model_dump(mode="json")
    except MissingKeyError:
        result["feeds"]["waqi"] = "unconfigured — WAQI_TOKEN missing (see SETUP-KEYS.md)"

    return result
