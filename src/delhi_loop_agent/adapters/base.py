"""Base adapter: every feed pull persists the RAW response, with a UTC
timestamp, under data/<feed>/ before any parsing happens. Parsed values
always reference the raw file they came from (provenance rule)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx


class MissingKeyError(RuntimeError):
    """Raised by keyed adapters when their env key is not configured."""


class BaseAdapter:
    name: str = "base"
    requires_key: str | None = None  # env var name, if any

    def __init__(self, data_dir: Path, timeout_s: float = 30.0):
        self.data_dir = Path(data_dir) / self.name
        self.timeout_s = timeout_s

    def persist_raw(self, label: str, payload: Any) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = self.data_dir / f"{stamp}_{label}.json"
        path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        return path

    def get_json(self, url: str, params: dict[str, Any] | None = None,
                 headers: dict[str, str] | None = None) -> Any:
        with httpx.Client(timeout=self.timeout_s) as client:
            resp = client.get(url, params=params, headers=headers)
            resp.raise_for_status()
            return resp.json()
