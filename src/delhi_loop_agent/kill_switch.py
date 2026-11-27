"""Kill switch — enforced in code, checked at every stage boundary,
before every model call, and immediately before an approval is recorded.

Engaged when either:
  * the environment variable DELHI_LOOP_HALT is set to a truthy value, or
  * the halt file (default ./HALT) exists.
"""

from __future__ import annotations

import os
from pathlib import Path


class HaltedError(RuntimeError):
    """Raised when a stage is attempted while the kill switch is engaged."""


def is_halted(halt_file: Path = Path("HALT")) -> bool:
    if os.environ.get("DELHI_LOOP_HALT", "").lower() in {"1", "true", "yes"}:
        return True
    return halt_file.exists()


def check_not_halted(halt_file: Path = Path("HALT"), where: str = "") -> None:
    if is_halted(halt_file):
        raise HaltedError(f"Kill switch engaged — refusing to proceed ({where or 'check'})")
