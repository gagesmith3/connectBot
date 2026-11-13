"""
Footer lines the bot adds itself, from the evidence an answer used. They are set
in code, not left to Claude, so a caveat that matters is never forgotten.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from datetime import date
from typing import Any

from .answer_spec import AnswerSpec, Evidence, used_evidence_keys

UNGROUNDED = "Some figures here could not be checked against the data."
SO_FAR = "Today is still running: these figures are so far (final at 00:20)."
SALES_SPLIT = "The studs/equipment split is the newer definition; it differs from the roundup email, totals match."
RECORDS_START = "Records start {date}."
QUOTES_COMPLETE = "Quotes are complete only from {date}."
NO_QUOTA = "There is no sales target or quota on record."

_SPLIT_TOOLS = {"v2_sales_summary", "v2_sales_totals", "v2_sales_equipment"}
_SPLIT_FIELDS = {"studs", "equipment", "mainEquipment", "accessories", "automation", "other", "category", "equipGroup"}
_QUOTA = re.compile(r"\b(quota|target|goal)s?\b", re.IGNORECASE)


def footer_lines(
    spec: AnswerSpec,
    evidence: Mapping[str, Evidence],
    question: str,
    worked_out_rows: int | None,
    ungrounded: bool,
    today: date,
) -> list[str]:
    used_keys = used_evidence_keys(spec, evidence)
    used = [item for key, item in evidence.items() if key in used_keys]
    lines: list[str] = []
    if worked_out_rows is not None:
        if worked_out_rows > 0:
            lines.append(f"Worked out from {worked_out_rows:,} records, not an official total")
        else:
            lines.append("Worked out in code, not an official total")
    if ungrounded:
        lines.append(UNGROUNDED)
    if any(_still_running(item, today) for item in used):
        lines.append(SO_FAR)
    if any(_uses_split(item, spec) for item in used):
        lines.append(SALES_SPLIT)
    for start in sorted({s for item in used for s in _before(item, "recordsFrom")}):
        lines.append(RECORDS_START.format(date=start))
    for start in sorted({s for item in used for s in _before(item, "quotesCompleteFrom")}):
        lines.append(QUOTES_COMPLETE.format(date=start))
    if _QUOTA.search(question) and any(item.tool.startswith("v2_sales_") for item in used):
        lines.append(NO_QUOTA)
    return lines


def _still_running(item: Evidence, today: date) -> bool:
    if item.tool == "core_heading_planning":
        day = item.params.get("date")
        return not day or str(day) == today.isoformat()
    if item.tool.startswith("v2_heading_"):
        return any(_number(d.get("provisionalDays")) > 0 for d in _dicts(item.data))
    return False


def _uses_split(item: Evidence, spec: AnswerSpec) -> bool:
    if not item.tool.startswith("v2_sales_"):
        return False
    if item.tool in _SPLIT_TOOLS or item.params.get("category") or item.params.get("equipGroup"):
        return True
    fields = {k.field.rsplit(".", 1)[-1] for k in spec.kpis if k.source == item.key}
    if spec.table and spec.table.source == item.key:
        fields |= {c.field for c in spec.table.columns}
    return bool(fields & _SPLIT_FIELDS)


def _before(item: Evidence, start_key: str) -> Iterator[str]:
    """The start date, when the range asked for begins before it."""
    data: dict[str, Any] = item.data if isinstance(item.data, dict) else {}
    raw_meta = data.get("meta")
    meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    start = meta.get(start_key) or data.get(start_key)
    if not isinstance(start, str):
        return
    froms = [meta.get("from")] + [d.get("from") for d in _dicts(data.get("periods"))]
    if any(isinstance(f, str) and f < start for f in froms):
        yield start


def _dicts(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _dicts(value)
    elif isinstance(node, list):
        for value in node:
            yield from _dicts(value)


def _number(value: Any) -> float:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0
