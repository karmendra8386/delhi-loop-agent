"""Audit-chain regression (v2): two AuditTrail instances interleaving
writes over one file must still produce a single verifiable chain.

Found live on 2026-12-14: the first watch cycle held one AuditTrail
while pipeline.run_live wrote through a second; the watch instance
chained onto its stale tail and forked the log (line 41 chained to
line 38, skipping 39-40). record() now refreshes the tail hash from
the file before appending.
"""

from __future__ import annotations

from pathlib import Path

from delhi_loop_agent.audit import AuditTrail


def test_interleaved_instances_do_not_fork_the_chain(tmp_path):
    path = tmp_path / "audit.jsonl"
    a = AuditTrail(path)
    b = AuditTrail(path)
    a.record("one", {"by": "a"})
    b.record("two", {"by": "b"})
    a.record("three", {"by": "a"})
    b.record("four", {"by": "b"})
    assert AuditTrail.verify(path)


def test_single_instance_chain_verifies(tmp_path):
    path = tmp_path / "audit.jsonl"
    trail = AuditTrail(path)
    for i in range(5):
        trail.record(f"event-{i}", {"i": i})
    assert AuditTrail.verify(path)


def test_tampering_breaks_verification(tmp_path):
    path = tmp_path / "audit.jsonl"
    trail = AuditTrail(path)
    trail.record("one", {"x": 1})
    trail.record("two", {"x": 2})
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    lines[0] = lines[0].replace('"x": 1', '"x": 999')
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert not AuditTrail.verify(path)
