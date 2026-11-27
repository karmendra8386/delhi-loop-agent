"""Keyed adapters must refuse loudly when their key is missing —
never fabricate data, never fail silently."""

import pytest

from delhi_loop_agent.adapters.base import MissingKeyError
from delhi_loop_agent.adapters.firms import FirmsAdapter
from delhi_loop_agent.adapters.openaq import OpenAQAdapter
from delhi_loop_agent.adapters.waqi import WaqiAdapter
from delhi_loop_agent.config import Settings
from delhi_loop_agent.schemas import NCR_CITIES


def _no_keys() -> Settings:
    return Settings(openaq_api_key=None, firms_map_key=None, waqi_token=None)


def test_openaq_requires_key():
    with pytest.raises(MissingKeyError):
        OpenAQAdapter(_no_keys()).list_locations(28.6139, 77.2090)


def test_firms_requires_key():
    with pytest.raises(MissingKeyError):
        FirmsAdapter(_no_keys()).fetch_fire_counts()


def test_waqi_requires_key():
    with pytest.raises(MissingKeyError):
        WaqiAdapter(_no_keys()).fetch_city(NCR_CITIES[0])
