"""Smoke tests: package imports, loop order, kill switch, audit chain."""

from pathlib import Path

import pytest

from delhi_loop_agent import __version__
from delhi_loop_agent.audit import AuditTrail
from delhi_loop_agent.config import Settings
from delhi_loop_agent.kill_switch import HaltedError, check_not_halted, is_halted
from delhi_loop_agent.schemas import NCR_CITIES
from delhi_loop_agent.state_machine import InvalidTransition, LoopStateMachine, Stage


def test_version():
    assert __version__ == "0.1.0"


def test_ncr_cities_cover_delhi_plus_four():
    names = {c.name for c in NCR_CITIES}
    assert names == {"Delhi", "Gurugram", "Noida", "Ghaziabad", "Faridabad"}


def test_loop_walks_in_declared_order(tmp_path: Path):
    sm = LoopStateMachine(AuditTrail(tmp_path / "audit.jsonl"), halt_file=tmp_path / "HALT")
    for nxt in [Stage.DETECT, Stage.ATTRIBUTE, Stage.BIGGEST_CAUSE, Stage.PLAN,
                Stage.APPROVE, Stage.MONITOR, Stage.ADJUST, Stage.DONE]:
        sm.advance(nxt)
    assert sm.stage is Stage.DONE


def test_undeclared_transition_rejected(tmp_path: Path):
    sm = LoopStateMachine(AuditTrail(tmp_path / "audit.jsonl"), halt_file=tmp_path / "HALT")
    with pytest.raises(InvalidTransition):
        sm.advance(Stage.PLAN)


def test_kill_switch_blocks_advance(tmp_path: Path):
    halt = tmp_path / "HALT"
    halt.write_text("stop")
    assert is_halted(halt)
    with pytest.raises(HaltedError):
        check_not_halted(halt)
    sm = LoopStateMachine(AuditTrail(tmp_path / "audit.jsonl"), halt_file=halt)
    with pytest.raises(HaltedError):
        sm.advance(Stage.DETECT)


def test_audit_chain_verifies(tmp_path: Path):
    path = tmp_path / "audit.jsonl"
    trail = AuditTrail(path)
    trail.record("a", {"n": 1})
    trail.record("b", {"n": 2})
    assert AuditTrail.verify(path)


def test_settings_report_missing_keys(monkeypatch):
    for var in ["OPENAQ_API_KEY", "FIRMS_MAP_KEY", "WAQI_TOKEN"]:
        monkeypatch.delenv(var, raising=False)
    assert set(Settings.from_env().missing_keys()) == {
        "OPENAQ_API_KEY", "FIRMS_MAP_KEY", "WAQI_TOKEN"}
