"""Append-only, hash-chained audit trail (JSONL).

Every stage transition, evidence snapshot, proposal, approval decision and
verdict is one line. Each line carries the SHA-256 of the previous line, so
any later edit breaks the chain and is detectable.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class AuditTrail:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._last_hash = self._tail_hash()

    def _tail_hash(self) -> str:
        if not self.path.exists():
            return "GENESIS"
        last = ""
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                last = line
        if not last:
            return "GENESIS"
        return hashlib.sha256(last.encode("utf-8")).hexdigest()

    def record(self, event_type: str, payload: dict[str, Any]) -> str:
        # Refresh the tail hash from the file before appending: several
        # AuditTrail instances can be alive over one log in a single
        # process (e.g. the watch cycle holds one while pipeline.run_live
        # writes through another), and an instance that chains onto its
        # own stale tail FORKS the chain — two heads, neither wrong
        # locally, the log unverifiable. Re-reading the tail at record
        # time makes interleaved instances chain onto the true last
        # line. (Two processes appending in the same instant can still
        # race; this agent's writers are sequential by design.)
        self._last_hash = self._tail_hash()
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "event": event_type,
            "prev_hash": self._last_hash,
            "payload": payload,
        }
        line = json.dumps(entry, sort_keys=True, default=str)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        self._last_hash = hashlib.sha256(line.encode("utf-8")).hexdigest()
        return self._last_hash

    @staticmethod
    def verify(path: Path) -> bool:
        prev = "GENESIS"
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            if entry.get("prev_hash") != prev:
                return False
            prev = hashlib.sha256(line.encode("utf-8")).hexdigest()
        return True
