"""
[DEV] and [DEV FULL] traces, built from AgentResult.dev_info and the evidence.

Evidence data has already been through the money gate for the asker, so the
FULL trace shows exactly what Claude saw, never more.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from .answer_spec import Evidence

TRACE_LIMIT = 2900  # Slack rejects a text block over 3000 characters


def dev_lines(dev_info: Mapping[str, Any]) -> list[str]:
    """Short trace for [DEV]: model, outcome, each tool call, evidence keys, gaps."""
    if not dev_info:
        return []
    lines = [
        f"*Model:* {dev_info.get('model')} (effort {dev_info.get('effort')})",
        f"*Outcome:* {dev_info.get('outcome')} in {dev_info.get('rounds')} round(s), {dev_info.get('seconds')}s",
    ]
    if dev_info.get("planner"):
        lines[0] += f", planner {dev_info['planner']}"
        if dev_info.get("depth"):
            lines[0] += f" (marked it {dev_info['depth']})"
    timings = dev_info.get("timings")
    if timings:
        lines[1] += " (" + ", ".join(f"{step} {seconds}s" for step, seconds in timings.items()) + ")"
    spend = dev_info.get("spend")
    if spend:
        lines.append(
            f"*Claude:* {spend.get('calls')} call(s), {spend.get('input_tokens')} in "
            f"({spend.get('cache_read_tokens')} cached), {spend.get('output_tokens')} out, "
            f"USD {float(spend.get('dollars') or 0.0):.4f}"
        )
    for call in dev_info.get("calls") or []:
        params = json.dumps(call.get("params") or {}, default=str)
        where = " (code)" if call.get("from_code") else ""
        key = f" [{call['key']}]" if call.get("key") else ""
        lines.append(f"`{call.get('tool')}` {params} -> {call.get('status')}, {call.get('rows')} rows{key}{where}")
    keys = dev_info.get("evidence_keys") or []
    if keys:
        lines.append("*Evidence:* " + ", ".join(keys))
    if dev_info.get("worked_out_rows") is not None:
        lines.append(f"*Worked out in code from:* {dev_info['worked_out_rows']} rows")
    for gap in dev_info.get("gaps") or []:
        lines.append(f"*Gap:* {gap.get('asked')} -> missing {gap.get('missing')}")
    if dev_info.get("bounces"):
        lines.append(f"*Grounding bounces:* {dev_info['bounces']}")
    return lines


def full_trace(dev_info: Mapping[str, Any], evidence: Mapping[str, Evidence], limit: int = TRACE_LIMIT) -> str:
    """JSON trace for [DEV FULL]: dev_info plus every gated evidence body."""
    payload = {
        **dev_info,
        "evidence": {
            key: {
                "tool": e.tool,
                "source": e.source,
                "params": e.params,
                "as_of": e.as_of,
                "rows": e.rows,
                "data": e.data,
            }
            for key, e in evidence.items()
        },
    }
    raw = json.dumps(payload, indent=1, default=str, ensure_ascii=False)
    if len(raw) > limit:
        raw = raw[: limit - 16] + "\n...(truncated)"
    return raw
