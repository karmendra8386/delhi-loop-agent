"""Runtime configuration, read from environment variables.

Keys are NEVER hard-coded. See .env.example / SETUP-KEYS.md.
Keyless feeds (Open-Meteo weather + air quality) need no configuration.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field


class Settings(BaseModel):
    # Keyed feeds (optional at import time; adapters fail loudly if missing)
    openaq_api_key: str | None = None
    firms_map_key: str | None = None
    waqi_token: str | None = None

    # Model access (via Argus policy layer)
    openai_api_key: str | None = None
    argus_base_url: str | None = None
    argus_api_key: str | None = None
    argus_budget_cap_usd: float | None = None

    # Local storage for raw feed pulls + audit trail
    data_dir: Path = Field(default=Path("data"))
    audit_dir: Path = Field(default=Path("audit"))

    # Kill switch: env flag or halt file (checked at every stage boundary)
    halt_file: Path = Field(default=Path("HALT"))

    @classmethod
    def from_env(cls) -> "Settings":
        cap = os.environ.get("ARGUS_BUDGET_CAP_USD") or None
        return cls(
            openaq_api_key=os.environ.get("OPENAQ_API_KEY") or None,
            firms_map_key=os.environ.get("FIRMS_MAP_KEY") or None,
            waqi_token=os.environ.get("WAQI_TOKEN") or None,
            openai_api_key=os.environ.get("OPENAI_API_KEY") or None,
            argus_base_url=os.environ.get("ARGUS_BASE_URL") or None,
            argus_api_key=os.environ.get("ARGUS_API_KEY") or None,
            argus_budget_cap_usd=float(cap) if cap else None,
            data_dir=Path(os.environ.get("DELHI_LOOP_DATA_DIR", "data")),
            audit_dir=Path(os.environ.get("DELHI_LOOP_AUDIT_DIR", "audit")),
            halt_file=Path(os.environ.get("DELHI_LOOP_HALT_FILE", "HALT")),
        )

    def missing_keys(self) -> list[str]:
        """Names of keyed feeds whose credentials are not configured."""
        missing = []
        if not self.openaq_api_key:
            missing.append("OPENAQ_API_KEY")
        if not self.firms_map_key:
            missing.append("FIRMS_MAP_KEY")
        if not self.waqi_token:
            missing.append("WAQI_TOKEN")
        return missing
