"""
Render an AnswerSpec into Slack blocks.

Every number in a KPI or table is read from the evidence here; the spec only
says which fields to show and how to format them. The footer names each source
with its as-of time, then the labels the bot adds itself (labels.footer_lines).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from slack_sdk.models.blocks import Block, ContextBlock, DividerBlock, SectionBlock, TableBlock
from slack_sdk.models.blocks.block_elements import MarkdownTextObject

from .answer_spec import (
    AnswerSpec,
    Column,
    Evidence,
    Kpi,
    Table,
    is_missing,
    never_read,
    resolve_path,
    table_rows,
    used_evidence_keys,
)
from .response_formatter import _MD_BOLD_RE, _split_sections

# Monospace width that still renders unwrapped in Slack on a phone (code-block fallback).
TABLE_WIDTH = 44
# Slack's table block: 10,000 characters across all tables in one message, 20 columns
# (100 rows; table.limit keeps answers far below that). A long cell is cut, not wrapped forever.
NATIVE_TABLE_CHARS = 10_000
NATIVE_MAX_COLUMNS = 20
NATIVE_CELL_CHARS = 80
_MIN_TEXT_COL = 6
_GAP = "  "
_NUMERIC_FORMATS = {"int", "qty", "pct", "usd"}
_SLACK_MAX_BLOCKS = 50
_MAX_FIELDS = 10
NOT_RECORDED = "not recorded"


def format_value(value: Any, fmt: str) -> str:
    if value is None:
        return "—"
    if fmt == "date":
        parsed = _parse_when(value)
        return _short_date(parsed) if parsed else str(value)
    if fmt in _NUMERIC_FORMATS:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return str(value)
        if fmt == "pct":
            return f"{_half_up(number, '1')}%"
        if fmt == "usd":
            return f"${number:,.0f}"
        if fmt == "qty":
            if abs(number) >= 1_000_000:
                return f"{_half_up(number / 1_000_000, '0.01')}M"
            if abs(number) >= 10_000:
                return f"{_half_up(number / 1_000, '1')}K"
        return f"{_half_up(number, '1'):,}"
    return str(value)


def _half_up(number: float, step: str) -> Decimal:
    """Round like a person would: 3.855 -> 3.86 and 2.5 -> 3 (float formatting
    gives 3.85 and round() gives 2)."""
    return Decimal(str(number)).quantize(Decimal(step), rounding=ROUND_HALF_UP)


def _parse_when(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _short_date(when: date) -> str:
    label = f"{when:%b} {when.day}"
    return label if when.year == date.today().year else f"{label}, {when.year}"


def _short_time(when: datetime) -> str:
    hour = when.hour % 12 or 12
    return f"{hour}:{when.minute:02d} {'AM' if when.hour < 12 else 'PM'}"


def _as_of_label(as_of: str) -> str:
    when = _parse_when(as_of)
    if when is None:
        return ""
    if when.tzinfo is not None:
        when = when.astimezone()  # server local time
    if when.date() == date.today():
        return _short_time(when)
    return f"{_short_date(when)}, {_short_time(when)}"


def _footer(evidence: Mapping[str, Evidence], used: set[str], lines: list[str]) -> ContextBlock | None:
    parts: dict[str, None] = {}  # ordered set
    kinds: set[str] = set()
    for key, item in evidence.items():
        if key not in used:
            continue
        if item.source == "computed":
            continue
        kinds.add(item.source)
        when = _as_of_label(item.as_of)
        name = "Core: live" if item.source == "core" else "v2: snapshot"
        parts[f"{name} {when}".strip()] = None
    if kinds == {"core", "v2"}:
        parts["Live and snapshot data combined"] = None
    for line in lines:
        parts[line] = None
    if not parts:
        return None
    return ContextBlock(elements=[MarkdownTextObject(text="  |  ".join(parts))])


_KPI_CHARS = 250  # Slack allows 2,000 per field; a KPI is one value


def _esc(text: str) -> str:
    """Slack's three control characters, so text from records or the model can't ping
    a channel (<!channel>) or dress up a link (<url|label>)."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _clean(text: str) -> str:
    return _esc(_MD_BOLD_RE.sub(r"*\1*", text).strip())


def _headline_block(headline: str) -> SectionBlock:
    return SectionBlock(text=f"*{_esc(headline.replace('*', '').strip())}*")


def _kpi_text(kpi: Kpi, evidence: Mapping[str, Evidence]) -> str:
    item = evidence.get(kpi.source)
    data = item.data if item else None
    value = resolve_path(data, kpi.field)
    if is_missing(value):
        return "—"
    if never_read(data, kpi.field):
        return NOT_RECORDED
    text = _esc(format_value(value, kpi.format))
    return text if len(text) <= _KPI_CHARS else text[: _KPI_CHARS - 1] + "…"


def _kpi_block(kpis: list[Kpi], evidence: Mapping[str, Evidence]) -> SectionBlock:
    fields = [MarkdownTextObject(text=f"*{_esc(kpi.label)}*\n{_kpi_text(kpi, evidence)}") for kpi in kpis[:_MAX_FIELDS]]
    return SectionBlock(fields=fields)


def _sort_key(field: str) -> Any:
    def key(row: dict[str, Any]) -> tuple[int, Any]:
        value = row.get(field)
        if isinstance(value, int | float):
            return (0, value)
        return (1, str(value or ""))

    return key


def _fit_widths(columns: list[Column], widths: list[int]) -> list[int]:
    widths = list(widths)
    total = sum(widths) + len(_GAP) * (len(widths) - 1)
    while total > TABLE_WIDTH:
        text_cols = [i for i, c in enumerate(columns) if c.format not in _NUMERIC_FORMATS and widths[i] > _MIN_TEXT_COL]
        if not text_cols:
            break
        widest = max(text_cols, key=lambda i: widths[i])
        widths[widest] -= 1
        total -= 1
    return widths


def _cell(text: str, width: int, numeric: bool) -> str:
    if len(text) > width:
        text = text[: width - 1] + "…"
    return text.rjust(width) if numeric else text.ljust(width)


def _cell_text(row: dict[str, Any], column: Column) -> str:
    if row.get("daysStored") == 0 and column.format in _NUMERIC_FORMATS:
        return NOT_RECORDED
    return format_value(row.get(column.field), column.format)


def _table_cells(table: Table, evidence: Mapping[str, Evidence]) -> tuple[list[list[str]], int]:
    """The shown rows as display strings (sorted, limited) and how many rows were left out."""
    rows = table_rows(evidence, table)
    if table.sort:
        field = table.sort.lstrip("-")
        numeric = [r for r in rows if isinstance(r.get(field), int | float)]
        other = [r for r in rows if not isinstance(r.get(field), int | float)]
        rows = sorted(numeric, key=_sort_key(field), reverse=table.sort.startswith("-")) + other
    shown, hidden = rows[: table.limit], max(0, len(rows) - table.limit)
    return [[_cell_text(row, c) for c in table.columns] for row in shown], hidden


def _more_line(hidden: int) -> list[Block]:
    return [ContextBlock(elements=[MarkdownTextObject(text=f"_…and {hidden} more_")])] if hidden else []


def _native_cell(text: str) -> str:
    text = text or ""
    return text if len(text) <= NATIVE_CELL_CHARS else text[: NATIVE_CELL_CHARS - 1] + "…"


def _native_table(table: Table, cells: list[list[str]]) -> tuple[TableBlock, int]:
    """Slack's table block. Cells are raw_text, which Slack never parses, so they are
    not escaped (an escaped `&amp;` would show as typed). Returns the block and the
    characters it uses toward Slack's per-message table limit."""
    columns = table.columns[:NATIVE_MAX_COLUMNS]
    header = [
        {
            "type": "rich_text",
            "elements": [
                {
                    "type": "rich_text_section",
                    "elements": [{"type": "text", "text": _native_cell(c.label) or " ", "style": {"bold": True}}],
                }
            ],
        }
        for c in columns
    ]
    body = [[_native_cell(value) or " " for value in row[: len(columns)]] for row in cells]
    rows: list[list[dict[str, Any]]] = [header] + [[{"type": "raw_text", "text": v} for v in row] for row in body]
    settings = [{"align": "right"} if c.format in _NUMERIC_FORMATS else {"is_wrapped": True} for c in columns]
    chars = sum(len(c.label) for c in columns) + sum(len(v) for row in body for v in row)
    return TableBlock(rows=rows, column_settings=settings), chars


def _table_blocks(table: Table, evidence: Mapping[str, Evidence], budget: list[int] | None = None) -> list[Block]:
    """A native table while the message's table budget lasts (`budget` holds the characters
    left, shared by every table in the message); otherwise the monospace code block."""
    cells, hidden = _table_cells(table, evidence)
    if budget is not None and cells:
        native, chars = _native_table(table, cells)
        if chars <= budget[0]:
            budget[0] -= chars
            return [native, *_more_line(hidden)]
    return _code_table(table, cells, hidden)


def _code_table(table: Table, cells: list[list[str]], hidden: int) -> list[Block]:
    widths = [max([len(c.label)] + [len(r[i]) for r in cells]) for i, c in enumerate(table.columns)]
    widths = _fit_widths(table.columns, widths)
    numeric_cols = [c.format in _NUMERIC_FORMATS for c in table.columns]

    def line(values: list[str]) -> str:
        return _GAP.join(_cell(v, w, n) for v, w, n in zip(values, widths, numeric_cols, strict=True)).rstrip()

    lines = [line([c.label for c in table.columns]), "-" * (sum(widths) + len(_GAP) * (len(widths) - 1))]
    lines += [line(r) for r in cells]
    return [SectionBlock(text="```" + "\n".join(lines) + "```"), *_more_line(hidden)]


def _body_blocks(body: str) -> list[Block]:
    return list(_split_sections(body)) if body.strip() else []


def render(
    spec: AnswerSpec, evidence: Mapping[str, Evidence], footer: list[str], *, native_tables: bool = True
) -> tuple[str, list[Block]]:
    """Return (plain fallback text, Slack blocks). Tables use Slack's table block unless
    `native_tables` is off or the message's tables would pass Slack's character limit."""
    budget = [NATIVE_TABLE_CHARS] if native_tables else None
    blocks: list[Block] = []
    text_lines: list[str] = []
    if spec.headline:
        blocks.append(_headline_block(spec.headline))
        text_lines.append(_esc(spec.headline.replace("*", "")))

    if spec.layout == "rundown":
        for section in spec.sections:
            blocks.append(DividerBlock())
            title = f"*{_esc(section.title.replace('*', ''))}*" if section.title else ""
            intro = "\n".join(part for part in (title, _clean(section.headline)) if part)
            if intro:
                blocks.append(SectionBlock(text=intro))
            if section.kpis:
                blocks.append(_kpi_block(section.kpis, evidence))
            blocks.extend(_body_blocks(_clean(section.body)))
            if section.table:
                blocks.extend(_table_blocks(section.table, evidence, budget))
            summary = ": ".join(part for part in (section.title, section.headline) if part)
            if summary:
                text_lines.append(_esc(summary.replace("*", "")))
    else:
        if spec.kpis and spec.layout != "prose":
            blocks.append(_kpi_block(spec.kpis, evidence))
        blocks.extend(_body_blocks(_clean(spec.body)))
        if spec.table and spec.layout == "table":
            blocks.extend(_table_blocks(spec.table, evidence, budget))
        if spec.body:
            text_lines.append(_esc(spec.body))

    blocks = blocks[: _SLACK_MAX_BLOCKS - 1]
    footer_block = _footer(evidence, used_evidence_keys(spec, evidence), footer)
    if footer_block is not None:
        blocks.append(footer_block)
        text_lines.extend(footer)
    return "\n".join(text_lines), blocks
