"""answer_renderer: an AnswerSpec plus evidence becomes Slack blocks.

Values in KPIs and tables come from the evidence; the spec only names fields.
"""

from __future__ import annotations

import json
from typing import Any

from src.connectbot.answer_renderer import format_value
from src.connectbot.answer_renderer import render as _render
from src.connectbot.answer_spec import AnswerSpec, parse_answer_spec
from tests.conftest import as_evidence, make_evidence


def render(
    spec: AnswerSpec, evidence: dict[str, Any], footer: list[str] | None = None, *, native_tables: bool = False
) -> tuple[str, list]:
    """Code-block tables unless asked: most tests below check the fallback layout."""
    return _render(spec, as_evidence(evidence), footer or [], native_tables=native_tables)


BREAKDOWN = {
    "group_by": "stud_size",
    "snapshot_ts": "2026-10-07T14:30:00",
    "rows": [
        {"group_value": "10-24", "lot_count": 14, "total_qty": 2363500},
        {"group_value": "1/4-20 X 1 CD FLANGED ALUMINUM 5000 SERIES", "lot_count": 27, "total_qty": 3855000},
        {"group_value": "8-32", "lot_count": 11, "total_qty": 2059000},
    ],
}
HEADING = {"data_date": "2026-10-07", "plan_studs": 320231, "actual_studs": 235495, "volume_pct": 73.54}


def _dicts(blocks: list) -> list[dict[str, Any]]:
    return [b.to_dict() if hasattr(b, "to_dict") else b for b in blocks]


def _all_text(blocks: list) -> str:
    return json.dumps(_dicts(blocks), ensure_ascii=False)


def _spec(raw: dict[str, Any], evidence: dict[str, Any]) -> AnswerSpec:
    spec = parse_answer_spec(json.dumps(raw), as_evidence(evidence))
    assert spec is not None
    return spec


def _code_block(blocks: list) -> str:
    for block in _dicts(blocks):
        text = (block.get("text") or {}).get("text", "")
        if text.startswith("```"):
            return text.strip("`")
    raise AssertionError("no code block")


# --- value formatting ---------------------------------------------------------


def test_format_value() -> None:
    assert format_value(3855000, "int") == "3,855,000"
    assert format_value(2363500, "qty") == "2.36M"
    assert format_value(3855000, "qty") == "3.86M"  # half-up, not binary-float 3.85
    assert format_value(235495, "qty") == "235K"
    assert format_value(950, "qty") == "950"
    assert format_value(73.54, "pct") == "74%"
    assert format_value(6500.92, "usd") == "$6,501"
    assert format_value("2026-10-07", "date") == "Oct 7"
    assert format_value(None, "int") == "—"
    assert format_value("n/a", "int") == "n/a"


def test_quick_renders_headline_kpi_fields_from_evidence_and_footer() -> None:
    evidence = {"heading_overall": HEADING}
    spec = _spec(
        {
            "layout": "quick",
            "headline": "We're at 74% of today's plan",
            "kpis": [
                {"field": "actual_studs", "label": "Studs", "format": "qty"},
                {"field": "volume_pct", "label": "Vs plan", "format": "pct"},
            ],
        },
        evidence,
    )

    text, blocks = render(spec, evidence)
    dicts = _dicts(blocks)

    assert dicts[0]["text"]["text"] == "*We're at 74% of today's plan*"
    fields = [f["text"] for f in dicts[1]["fields"]]
    assert fields == ["*Studs*\n235K", "*Vs plan*\n74%"]
    assert dicts[-1]["type"] == "context"
    assert "Core: live" in dicts[-1]["elements"][0]["text"]
    assert text.startswith("We're at 74% of today's plan")


def test_table_values_come_from_evidence_sorted_and_limited() -> None:
    evidence = {"backlog_breakdown": BREAKDOWN}
    spec = _spec(
        {
            "layout": "table",
            "headline": "Backlog by stud size",
            "table": {
                "columns": [
                    {"field": "group_value", "label": "Size"},
                    {"field": "total_qty", "label": "Qty", "format": "int"},
                ],
                "sort": "-total_qty",
                "limit": 2,
            },
        },
        evidence,
    )

    _, blocks = render(spec, evidence)
    lines = _code_block(blocks).splitlines()

    assert lines[0].split() == ["Size", "Qty"]
    assert lines[2].endswith("3,855,000")
    assert lines[3].startswith("10-24") and lines[3].endswith("2,363,500")
    assert len(lines) == 4  # header, rule, 2 rows
    assert "…and 1 more" in _all_text(blocks)


def test_table_fits_a_phone_and_truncates_long_labels() -> None:
    evidence = {"backlog_breakdown": BREAKDOWN}
    spec = _spec(
        {
            "layout": "table",
            "headline": "x",
            "table": {
                "columns": [
                    {"field": "group_value", "label": "Size"},
                    {"field": "lot_count", "label": "Lots", "format": "int"},
                    {"field": "total_qty", "label": "Qty", "format": "int"},
                ]
            },
        },
        evidence,
    )
    lines = _code_block(render(spec, evidence)[1]).splitlines()
    assert all(len(line) <= 44 for line in lines)
    assert any("…" in line for line in lines)


def test_numbers_in_the_spec_never_reach_the_table() -> None:
    evidence = {"backlog_breakdown": BREAKDOWN}
    raw = {
        "layout": "table",
        "headline": "x",
        "table": {"columns": [{"field": "group_value"}, {"field": "total_qty", "value": 999999999}]},
    }
    _, blocks = render(_spec(raw, evidence), evidence)
    assert "999" not in _code_block(blocks)


# --- rundown ------------------------------------------------------------------


def test_rundown_renders_each_section_with_a_divider_between() -> None:
    evidence = {"heading_overall": HEADING, "backlog_breakdown": BREAKDOWN}
    spec = _spec(
        {
            "layout": "rundown",
            "headline": "Morning rundown",
            "sections": [
                {
                    "title": "Heading",
                    "headline": "74% of plan",
                    "kpis": [{"source": "heading_overall", "field": "actual_studs", "format": "qty"}],
                },
                {
                    "title": "Backlog",
                    "headline": "1/4-20 leads",
                    "table": {"source": "backlog_breakdown", "columns": [{"field": "group_value"}]},
                },
            ],
        },
        evidence,
    )
    text, blocks = render(spec, evidence)
    dicts = _dicts(blocks)
    types = [d["type"] for d in dicts]

    assert dicts[0]["text"]["text"] == "*Morning rundown*"
    assert types.count("divider") == 2
    assert "*Heading*" in _all_text(blocks) and "*Backlog*" in _all_text(blocks)
    assert dicts[-1]["elements"][0]["text"] == "Core: live 2:30 PM"
    assert "Heading: 74% of plan" in text


# --- prose / limits -----------------------------------------------------------


def test_prose_renders_headline_and_body() -> None:
    evidence = {"backlog": {"snapshot_ts": "2026-10-07T06:00:00"}}
    spec = _spec({"layout": "prose", "headline": "Backlog is steady", "body": "Nothing unusual today."}, evidence)
    text, blocks = render(spec, evidence)
    assert "*Backlog is steady*" in _all_text(blocks)
    assert "Nothing unusual today." in _all_text(blocks)
    assert text == "Backlog is steady\nNothing unusual today."


def test_markdown_double_bold_is_fixed() -> None:
    evidence = {"backlog": {}}
    spec = _spec({"layout": "prose", "headline": "x", "body": "We're **70%** there"}, evidence)
    assert "*70%*" in _all_text(render(spec, evidence)[1])


def test_long_body_stays_within_slack_section_limit() -> None:
    evidence = {"backlog": {}}
    spec = _spec({"layout": "prose", "headline": "x", "body": "word " * 600}, evidence)
    for block in _dicts(render(spec, evidence)[1]):
        assert len((block.get("text") or {}).get("text", "")) <= 3000


def test_no_evidence_means_no_footer() -> None:
    spec = _spec({"layout": "prose", "headline": "Hi"}, {})
    _, blocks = render(spec, {})
    assert [d["type"] for d in _dicts(blocks)] == ["section"]


def test_dates_outside_this_year_show_the_year() -> None:
    assert format_value("2025-08-19", "date") == "Aug 19, 2025"


def test_never_read_day_renders_not_recorded() -> None:
    periods = {"day": {"daysStored": 0, "actualStuds": 0}, "wtd": {"daysStored": 3, "actualStuds": 900}}
    evidence = {"v2_heading_summary#1": {"periods": periods}}
    spec = _spec(
        {
            "layout": "quick",
            "headline": "x",
            "kpis": [
                {"field": "periods.day.actualStuds", "label": "Day", "format": "int"},
                {"field": "periods.wtd.actualStuds", "label": "Week", "format": "int"},
            ],
        },
        evidence,
    )
    fields = [f["text"] for f in _dicts(render(spec, evidence)[1])[1]["fields"]]
    assert fields == ["*Day*\nnot recorded", "*Week*\n900"]


def test_never_read_row_renders_not_recorded_in_tables() -> None:
    rows = [
        {"from": "2026-10-04", "daysStored": 0, "actualStuds": 0},
        {"from": "2026-10-05", "daysStored": 1, "actualStuds": 812},
    ]
    evidence = {"v2_heading_totals#1": {"data": rows}}
    columns = [
        {"field": "from", "label": "Day", "format": "date"},
        {"field": "actualStuds", "label": "Studs", "format": "int"},
    ]
    spec = _spec({"layout": "table", "headline": "x", "table": {"rows": "data", "columns": columns}}, evidence)
    code = _code_block(render(spec, evidence)[1])
    assert "not recorded" in code and "812" in code


def test_footer_names_sources_and_mix() -> None:
    evidence = {
        "core_heading_planning#1": make_evidence("core_heading_planning#1", {"plan": {}}, as_of="2026-10-07T14:05:00"),
        "v2_heading_totals#1": make_evidence("v2_heading_totals#1", {"data": []}, as_of="2026-10-07T14:00:00"),
    }
    spec = _spec({"layout": "prose", "headline": "x"}, evidence)
    blocks = render(spec, evidence, ["Worked out from 3 records, not an official total"])[1]
    footer = _dicts(blocks)[-1]["elements"][0]["text"]
    assert footer.startswith("Core: live 2:05 PM  |  v2: snapshot 2:00 PM  |  Live and snapshot data combined")
    assert footer.endswith("Worked out from 3 records, not an official total")


def test_footer_lists_each_tool_source_once() -> None:
    keys = ("core_equipment_stock#1", "core_equipment_builds#1")
    evidence = {k: make_evidence(k, {}, as_of="2026-10-07T14:05:00") for k in keys}
    spec = _spec({"layout": "prose", "headline": "x"}, evidence)
    footer = _dicts(render(spec, evidence)[1])[-1]["elements"][0]["text"]
    assert footer == "Core: live 2:05 PM"


# --- review fixes (2026-11-16) ----------------------------------------------------


def test_kpi_naming_a_list_or_object_is_dropped() -> None:
    data = {"data": [{"units": 3}, {"units": 4}], "meta": {"total": 2}, "count": 2}
    spec = _spec(
        {
            "layout": "quick",
            "headline": "Stock",
            "kpis": [
                {"source": "x#1", "field": "data", "label": "All rows"},
                {"source": "x#1", "field": "meta", "label": "Meta"},
                {"source": "x#1", "field": "count", "label": "Rows", "format": "int"},
            ],
        },
        {"x#1": data},
    )
    assert [k.label for k in spec.kpis] == ["Rows"]


def test_long_kpi_text_is_cut_to_fit_a_slack_field() -> None:
    spec = _spec(
        {"layout": "quick", "headline": "Note", "kpis": [{"source": "x#1", "field": "note", "label": "Note"}]},
        {"x#1": {"note": "word " * 1000}},
    )
    _, blocks = render(spec, {"x#1": {"note": "word " * 1000}})
    fields = [f["text"] for b in _dicts(blocks) for f in (b.get("fields") or [])]
    assert fields and all(len(text) <= 300 for text in fields)


def test_slack_control_markup_in_text_and_values_is_escaped() -> None:
    data = {"customer": "<!channel> Acme & Co"}
    spec = _spec(
        {
            "layout": "quick",
            "headline": "Ping <!here>",
            "body": "See <https://evil.example|Connect> now",
            "kpis": [{"source": "x#1", "field": "customer", "label": "Customer <!everyone>"}],
        },
        {"x#1": data},
    )
    text, blocks = render(spec, {"x#1": data})
    everything = _all_text(blocks) + text
    for raw in ("<!channel>", "<!here>", "<!everyone>", "<https://evil.example|Connect>"):
        assert raw not in everything
    assert "&lt;!channel&gt; Acme &amp; Co" in _all_text(blocks)


# --- native Slack table block ---------------------------------------------------------

_TABLE_SPEC = {
    "layout": "table",
    "headline": "Backlog by size",
    "table": {
        "columns": [
            {"field": "group_value", "label": "Size"},
            {"field": "lot_count", "label": "Lots", "format": "int"},
            {"field": "total_qty", "label": "Qty", "format": "int"},
        ],
        "sort": "-total_qty",
        "limit": 2,
    },
}


def _tables(blocks: list) -> list[dict[str, Any]]:
    return [b for b in _dicts(blocks) if b.get("type") == "table"]


def test_native_table_has_bold_header_raw_text_cells_and_right_aligned_numbers() -> None:
    evidence = {"backlog_breakdown": BREAKDOWN}
    blocks = render(_spec(_TABLE_SPEC, evidence), evidence, native_tables=True)[1]
    [table] = _tables(blocks)
    header, *rows = table["rows"]
    assert [cell["elements"][0]["elements"][0]["text"] for cell in header] == ["Size", "Lots", "Qty"]
    assert header[0]["elements"][0]["elements"][0]["style"] == {"bold": True}
    assert rows[0][0] == {"type": "raw_text", "text": "1/4-20 X 1 CD FLANGED ALUMINUM 5000 SERIES"}
    assert rows[0][2]["text"] == format_value(3855000, "int")
    assert len(rows) == 2
    assert table["column_settings"] == [{"is_wrapped": True}, {"align": "right"}, {"align": "right"}]
    assert "…and 1 more" in _all_text(blocks)
    assert "```" not in _all_text(blocks)


def test_native_table_cells_are_not_escaped() -> None:
    evidence = {"rows": {"data": [{"name": "A & B <x>", "n": 1}]}}
    spec = _spec(
        {
            "layout": "table",
            "headline": "x",
            "table": {"source": "rows", "rows": "data", "columns": [{"field": "name", "label": "Name"}]},
        },
        evidence,
    )
    [table] = _tables(render(spec, evidence, native_tables=True)[1])
    assert table["rows"][1][0]["text"] == "A & B <x>"


def test_tables_past_the_message_limit_fall_back_to_code_blocks() -> None:
    long_rows = [{"name": "x" * 70, "n": i} for i in range(20)]
    evidence = {"a": {"data": long_rows}, "b": {"data": long_rows}}

    def section(key: str) -> dict[str, Any]:
        return {
            "title": key,
            "headline": key,
            # 15 rows (the spec's cap) x 6 columns x 70 chars: one fits in 10,000, two don't
            "table": {
                "source": key,
                "rows": "data",
                "columns": [{"field": "name", "label": f"C{i}"} for i in range(6)],
            },
        }

    spec = _spec({"layout": "rundown", "headline": "x", "sections": [section("a"), section("b")]}, evidence)
    blocks = render(spec, evidence, native_tables=True)[1]
    assert len(_tables(blocks)) == 1
    assert _code_block(blocks)


def test_native_tables_off_gives_the_code_block() -> None:
    evidence = {"backlog_breakdown": BREAKDOWN}
    blocks = render(_spec(_TABLE_SPEC, evidence), evidence, native_tables=False)[1]
    assert not _tables(blocks)
    assert _code_block(blocks)
