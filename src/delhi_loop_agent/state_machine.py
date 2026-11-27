"""Explicit deterministic state machine for the loop.

No agent framework: stages advance only through declared transitions, the
kill switch is checked at every stage boundary, and every transition is
written to the audit trail. The model may draft text inside a stage; it can
never move the machine.
"""

from __future__ import annotations

from enum import Enum
from pathlib import Path

from .audit import AuditTrail
from .kill_switch import check_not_halted


class Stage(str, Enum):
    WATCH = "watch"
    DETECT = "detect"
    ATTRIBUTE = "attribute"
    BIGGEST_CAUSE = "biggest_cause"
    PLAN = "plan"
    APPROVE = "approve"
    MONITOR = "monitor"
    ADJUST = "adjust"
    DONE = "done"
    HALTED = "halted"


TRANSITIONS: dict[Stage, set[Stage]] = {
    Stage.WATCH: {Stage.DETECT, Stage.HALTED},
    Stage.DETECT: {Stage.ATTRIBUTE, Stage.WATCH, Stage.HALTED},
    Stage.ATTRIBUTE: {Stage.BIGGEST_CAUSE, Stage.HALTED},
    Stage.BIGGEST_CAUSE: {Stage.PLAN, Stage.HALTED},
    Stage.PLAN: {Stage.APPROVE, Stage.HALTED},
    Stage.APPROVE: {Stage.MONITOR, Stage.PLAN, Stage.HALTED},
    Stage.MONITOR: {Stage.ADJUST, Stage.HALTED},
    Stage.ADJUST: {Stage.WATCH, Stage.DONE, Stage.HALTED},
    Stage.DONE: set(),
    Stage.HALTED: set(),
}


class InvalidTransition(RuntimeError):
    pass


class LoopStateMachine:
    def __init__(self, audit: AuditTrail, halt_file: Path = Path("HALT")):
        self.stage = Stage.WATCH
        self.audit = audit
        self.halt_file = halt_file
        self.audit.record("run_started", {"stage": self.stage.value})

    def advance(self, to: Stage, note: str = "") -> Stage:
        if to is not Stage.HALTED:
            check_not_halted(self.halt_file, where=f"transition {self.stage.value}->{to.value}")
        if to not in TRANSITIONS[self.stage]:
            raise InvalidTransition(f"{self.stage.value} -> {to.value} is not a declared transition")
        previous = self.stage
        self.stage = to
        self.audit.record(
            "stage_transition",
            {"from": previous.value, "to": to.value, "note": note},
        )
        return self.stage
