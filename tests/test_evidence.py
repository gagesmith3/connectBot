"""[DEV] / [DEV FULL] traces from the agent's dev_info and gated evidence."""

from __future__ import annotations

import json

from src.connectbot.evidence import dev_lines, full_trace
from tests.conftest import make_evidence

DEV = {
    "planner": "claude-haiku-5-5",
    "spend": {"calls": 2, "input_tokens": 9000, "output_tokens": 400, "cache_read_tokens": 8000, "dollars": 0.01234},
    "model": "claude-opus-5-5",
    "timings": {"plan": 1.1, "fetch": 0.4, "explain": 2.7},
    "effort": "medium",
    "depth": "full",
    "outcome": "worked_out",
    "rounds": 3,
    "seconds": 4.2,
    "calls": [
        {"tool": "core_equipment_stock", "params": {}, "status": 200, "rows": 12, "key": "core_equipment_stock#1"},
        {"tool": "v2_heading", "params": {"from": "2026-10-01"}, "status": 0, "rows": 0},
        {"tool": "v2_heading", "params": {}, "status": 200, "rows": 30, "key": "v2_heading#1", "from_code": True},
    ],
    "evidence_keys": ["core_equipment_stock#1", "v2_heading#1"],
    "worked_out_rows": 30,
    "gaps": [{"asked": "parts below minimum", "missing": "no endpoint", "would_need": "x"}],
    "bounces": 1,
}


def test_dev_lines_show_each_call_and_outcome() -> None:
    text = "\n".join(dev_lines(DEV))
    assert "claude-opus-5-5 (effort medium)" in text and "planner claude-haiku-5-5 (marked it full)" in text
    assert "*Claude:* 2 call(s), 9000 in (8000 cached), 400 out, USD 0.0123" in text
    assert "worked_out in 3 round(s), 4.2s (plan 1.1s, fetch 0.4s, explain 2.7s)" in text
    assert "`core_equipment_stock` {} -> 200, 12 rows [core_equipment_stock#1]" in text
    assert '`v2_heading` {"from": "2026-10-01"} -> 0, 0 rows' in text
    assert "[v2_heading#1] (code)" in text
    assert "*Evidence:* core_equipment_stock#1, v2_heading#1" in text
    assert "parts below minimum" in text and "*Grounding bounces:* 1" in text


def test_empty_dev_info_gives_no_lines() -> None:
    assert dev_lines({}) == []


def test_full_trace_carries_gated_bodies_and_truncates() -> None:
    evidence = {"core_equipment_stock#1": make_evidence("core_equipment_stock#1", {"data": [{"units": 7}]})}
    trace = json.loads(full_trace(DEV, evidence))
    assert trace["evidence"]["core_equipment_stock#1"]["data"] == {"data": [{"units": 7}]}
    big = {"k#1": make_evidence("core_equipment_stock#1", {"data": ["x" * 50] * 200})}
    clipped = full_trace(DEV, big, limit=500)
    assert len(clipped) <= 500 and clipped.endswith("...(truncated)")
