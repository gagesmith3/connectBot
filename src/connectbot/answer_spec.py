"""
The answer spec: the shape Claude returns for an answer, through the
`submit_answer` tool.

Claude picks a layout and writes the words (headline, body). For KPIs and
tables it only *names fields* in the evidence; answer_renderer pulls the values,
so Claude never retypes a number that ends up in a KPI or table.
parse_answer_spec drops anything that doesn't resolve against the evidence.

Evidence is what the bot fetched this turn, already through the money gate:
one item per tool call ("core_equipment_stock#1", "v2_heading_totals#2") plus
one per code-execution run whose last stdout line was a JSON object
("computed#1").
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

LAYOUTS = ("quick", "table", "rundown", "prose")
FORMATS = ("int", "qty", "pct", "usd", "date", "text")
STATUSES = ("answered", "no_data")

MAX_KPIS = 6
MAX_TABLE_ROWS = 15
MAX_SECTIONS = 5
_MAX_TEXT = 2500

_MISSING = object()

# Legacy: read only by the OpenRouter orchestrator, which phase 5 Task 9 deletes with it.
JSON_SCHEMA_PROMPT = """Reply with ONE JSON object and nothing else:
{
  "layout": "quick" | "table" | "rundown" | "prose",
  "headline": "one short line that answers the question, with the key number",
  "body": "optional, ONE short sentence of context the kpis don't show",
  "kpis": [{"source": "<tool>", "field": "<field>", "label": "Short label", "format": "qty"}],
  "table": {"source": "<tool>", "rows": "rows", "columns": [{"field": "<row field>", "label": "Header", "format": "int"}],
            "sort": "-<row field>", "limit": 10},
  "sections": [{"title": "Heading", "headline": "...", "body": "...", "kpis": [...], "table": {...}}],
  "insights": [{"id": "<computed fact id>", "text": "your phrasing of that fact"}]
}
Choosing a layout:
- quick: status / single-number questions ("how's heading today?") â€” headline + 2-4 kpis.
- table: lists, rankings, breakdowns, comparisons across rows â€” headline + table.
- rundown: several topics at once (morning rundown) â€” one section per topic.
- prose: explanations or anything that doesn't fit the others â€” headline + body.
Rules:
- "source" is the tool / endpoint name the data came from; omit it when there is only one.
- "field" names a key in that data; use dots for nesting (e.g. "daily.sales_total").
- Table "rows" is the key holding the row list (usually "rows"); columns name keys inside each row.
- Never put numbers in kpis/table yourself â€” only field names. Numbers in headline/body must come from the evidence.
- format: int (1,234), qty (1.2M), pct (value already in percent), usd, date, text.
- Don't repeat yourself: the body must not restate a kpi, and an insight must add something the
  headline, body and kpis don't already say. Leave body/insights out rather than repeat.
- insights: 0-2 items, ONLY ids from "Computed facts"; skip if none are worth saying.
- Slack mrkdwn in text fields: *single asterisks* for bold, no markdown tables or headings."""


@dataclass(frozen=True)
class Evidence:
    key: str  # "core_equipment_stock#1", "v2_heading_totals#2", "computed#1"
    tool: str  # catalogue name, or "code_execution"
    source: Literal["core", "v2", "computed"]
    params: dict[str, Any]
    data: Any  # gated body, or parsed stdout JSON for computed
    as_of: str  # ISO time the figures are as of
    rows: int  # length of the entry's row list, else 1


@dataclass
class Kpi:
    source: str
    field: str
    label: str
    format: str


@dataclass
class Column:
    field: str
    label: str
    format: str


@dataclass
class Table:
    source: str
    rows_path: str
    columns: list[Column]
    sort: str | None
    limit: int


@dataclass
class Section:
    title: str
    headline: str
    body: str = ""
    kpis: list[Kpi] = field(default_factory=list)
    table: Table | None = None


@dataclass
class AnswerSpec:
    layout: str
    headline: str
    body: str = ""
    kpis: list[Kpi] = field(default_factory=list)
    table: Table | None = None
    sections: list[Section] = field(default_factory=list)
    status: str = "answered"

    def sources(self) -> set[str]:
        """Evidence keys this answer reads values from."""
        used = {k.source for k in self.kpis}
        if self.table:
            used.add(self.table.source)
        for section in self.sections:
            used |= {k.source for k in section.kpis}
            if section.table:
                used.add(section.table.source)
        return used


def used_evidence_keys(spec: AnswerSpec, evidence: Mapping[str, Evidence]) -> set[str]:
    """Evidence an answer rests on: the keys it names, or everything fetched this
    turn when it names none (prose) or names computed evidence (the script read
    the other results)."""
    named = spec.sources()
    if not named or any(evidence[k].source == "computed" for k in named if k in evidence):
        return set(evidence)
    return named & set(evidence)


_KPI_SCHEMA = {
    "type": "object",
    "properties": {
        "source": {"type": "string", "description": "Evidence key the value comes from, e.g. v2_heading_totals#1."},
        "field": {
            "type": "string",
            "description": "Dotted path in that evidence, e.g. periods.wtd.actualStuds or data.0.units.",
        },
        "label": {"type": "string"},
        "format": {"type": "string", "enum": list(FORMATS)},
    },
    "required": ["field", "label"],
}
_TABLE_SCHEMA = {
    "type": "object",
    "properties": {
        "source": {"type": "string", "description": "Evidence key of the rows."},
        "rows": {"type": "string", "description": "Dotted path to the row list, e.g. data."},
        "columns": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "field": {"type": "string"},
                    "label": {"type": "string"},
                    "format": {"type": "string", "enum": list(FORMATS)},
                },
                "required": ["field", "label"],
            },
        },
        "sort": {"type": "string", "description": "Row field to sort by; prefix - for descending."},
        "limit": {"type": "integer"},
    },
    "required": ["rows", "columns"],
}

SUBMIT_ANSWER_TOOL: dict[str, Any] = {
    "name": "submit_answer",
    "description": (
        "Finish the turn: call this exactly once with your answer. Name evidence fields for every KPI and "
        "table value; never type those numbers yourself. Any number in headline or body must appear in the "
        "evidence (a tool result or a code-execution JSON line), or the answer is sent back.\n"
        "Layouts: quick = status or one number (headline + 2-4 kpis); table = lists, rankings, breakdowns; "
        "rundown = several topics (one section each); prose = explanations.\n"
        "Text uses Slack mrkdwn: *single asterisks* for bold, no markdown tables or headings. The body adds "
        "one short sentence the kpis don't show, or is left out.\n"
        "status: answered, or no_data when the tools returned nothing for what was asked."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "layout": {"type": "string", "enum": list(LAYOUTS)},
            "headline": {"type": "string", "description": "One short line that answers the question."},
            "body": {"type": "string"},
            "kpis": {"type": "array", "items": _KPI_SCHEMA},
            "table": _TABLE_SCHEMA,
            "sections": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "headline": {"type": "string"},
                        "body": {"type": "string"},
                        "kpis": {"type": "array", "items": _KPI_SCHEMA},
                        "table": _TABLE_SCHEMA,
                    },
                },
            },
            "status": {"type": "string", "enum": list(STATUSES)},
        },
        "required": ["layout", "headline", "status"],
    },
}


def _step(current: Any, part: str) -> Any:
    if isinstance(current, dict) and part in current:
        return current[part]
    if isinstance(current, list) and part.isdigit() and int(part) < len(current):
        return current[int(part)]
    return _MISSING


def resolve_path(data: Any, path: str) -> Any:
    """Follow a dotted path through dicts (and list indexes like `data.0`); _MISSING if absent."""
    current = data
    for part in path.split("."):
        current = _step(current, part)
        if current is _MISSING:
            return _MISSING
    return current


def never_read(data: Any, path: str) -> bool:
    """True when the value at `path` sits inside a period with daysStored == 0."""
    current = data
    for part in path.split("."):
        if isinstance(current, dict) and current.get("daysStored") == 0:
            return True
        current = _step(current, part)
        if current is _MISSING:
            return False
    return False


def is_missing(value: Any) -> bool:
    return value is _MISSING


def table_rows(evidence: Mapping[str, Evidence], table: Table) -> list[dict[str, Any]]:
    item = evidence.get(table.source)
    rows = resolve_path(item.data if item else None, table.rows_path)
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _extract_json(raw: str) -> dict[str, Any] | None:
    text = re.sub(r"```(?:json)?", "", raw or "")
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _text(value: Any, limit: int = _MAX_TEXT) -> str:
    return str(value).strip()[:limit] if isinstance(value, str | int | float) else ""


def _format(value: Any) -> str:
    return value if value in FORMATS else "text"


def _source(raw: dict[str, Any], evidence: Mapping[str, Evidence]) -> str | None:
    source = raw.get("source")
    if source is None and len(evidence) == 1:
        return next(iter(evidence))
    return source if isinstance(source, str) and source in evidence else None


def _parse_kpis(raw: Any, evidence: Mapping[str, Evidence]) -> list[Kpi]:
    kpis: list[Kpi] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        source = _source(item, evidence)
        path = item.get("field")
        if source is None or not isinstance(path, str) or is_missing(resolve_path(evidence[source].data, path)):
            continue
        label = _text(item.get("label"), 40) or path.rsplit(".", 1)[-1].replace("_", " ")
        kpis.append(Kpi(source=source, field=path, label=label, format=_format(item.get("format"))))
    return kpis[:MAX_KPIS]


def _parse_table(raw: Any, evidence: Mapping[str, Evidence]) -> Table | None:
    if not isinstance(raw, dict):
        return None
    source = _source(raw, evidence)
    if source is None:
        return None
    rows_raw = raw.get("rows")
    rows_path = rows_raw if isinstance(rows_raw, str) else "rows"
    table = Table(source=source, rows_path=rows_path, columns=[], sort=None, limit=MAX_TABLE_ROWS)
    rows = table_rows(evidence, table)
    if not rows:
        return None
    known = set(rows[0])
    for column in raw.get("columns") or []:
        if isinstance(column, dict) and column.get("field") in known:
            name = column["field"]
            label = _text(column.get("label"), 24) or name.replace("_", " ")
            table.columns.append(Column(field=name, label=label, format=_format(column.get("format"))))
    if not table.columns:
        return None
    sort = raw.get("sort")
    if isinstance(sort, str) and sort.lstrip("-") in known:
        table.sort = sort
    try:
        table.limit = max(1, min(int(raw.get("limit") or MAX_TABLE_ROWS), MAX_TABLE_ROWS))
    except (TypeError, ValueError):
        table.limit = MAX_TABLE_ROWS
    return table


def _parse_sections(raw: Any, evidence: Mapping[str, Evidence]) -> list[Section]:
    sections: list[Section] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        section = Section(
            title=_text(item.get("title"), 80),
            headline=_text(item.get("headline"), 300),
            body=_text(item.get("body"), 800),
            kpis=_parse_kpis(item.get("kpis"), evidence),
            table=_parse_table(item.get("table"), evidence),
        )
        if section.headline or section.body or section.kpis or section.table:
            sections.append(section)
    return sections[:MAX_SECTIONS]


def parse_answer_spec(raw: dict[str, Any] | str, evidence: Mapping[str, Evidence]) -> AnswerSpec | None:
    """Validate Claude's answer (the submit_answer input, or JSON in text).
    None means "not a usable spec": the caller renders the text as prose."""
    data = raw if isinstance(raw, dict) else _extract_json(raw)
    if data is None:
        return None
    headline = _text(data.get("headline"), 300)
    body = _text(data.get("body"))
    if not headline and not body:
        return None

    layout_raw = data.get("layout")
    layout = layout_raw if isinstance(layout_raw, str) and layout_raw in LAYOUTS else "prose"
    status_raw = data.get("status")
    spec = AnswerSpec(
        layout=layout,
        headline=headline,
        body=body,
        kpis=_parse_kpis(data.get("kpis"), evidence),
        table=_parse_table(data.get("table"), evidence),
        sections=_parse_sections(data.get("sections"), evidence),
        status=status_raw if status_raw in STATUSES else "answered",
    )
    # A layout whose structure didn't survive validation degrades to quick.
    if (spec.layout == "table" and spec.table is None) or (spec.layout == "rundown" and not spec.sections):
        spec.layout = "quick"
    return spec
