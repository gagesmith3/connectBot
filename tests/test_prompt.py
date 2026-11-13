"""The system prompt and the per-question user turn."""

from __future__ import annotations

from datetime import datetime

from src.connectbot.catalog import load_catalog
from src.connectbot.gate import for_user
from src.connectbot.prompt import (
    FETCH_MORE_TOOL,
    REPORT_GAP_TOOL,
    calls_schema,
    more_turn,
    planner_system,
    system_prompt,
    user_turn,
)

ENTRIES = load_catalog()[0]


def test_explainer_prompt_has_the_rules_and_no_date_or_tool_list() -> None:
    text = system_prompt()[0]["text"]
    for phrase in (
        "submit_answer",
        "report_gap",
        "fetch_more",
        "2025-01-21",
        "2025-01-24",
        "2026-04-01",
        "2015",
        "no sales target or quota",
        "can only read",
        "in the same reply",
    ):
        assert phrase in text, phrase
    assert "2026-10-07" not in text and "U_" not in text
    assert "core_equipment_stock(" not in text and "v2_sales_summary" not in text and "Not for:" not in text


def test_planner_prompt_lists_only_offered_tools_and_is_stable() -> None:
    assert planner_system(ENTRIES, False) == planner_system(list(reversed(ENTRIES)), False)
    open_text = planner_system(ENTRIES, False)[0]["text"]
    sales_text = planner_system(ENTRIES, True)[0]["text"]
    assert "core_equipment_stock(" in open_text and "v2_sales_summary(" not in open_text
    assert "v2_sales_summary(" in sales_text
    assert "2026-10-07" not in open_text and "Already fetched" in open_text


def test_fetch_more_tool_takes_a_plain_need() -> None:
    schema = FETCH_MORE_TOOL["input_schema"]
    assert FETCH_MORE_TOOL["name"] == "fetch_more" and schema["required"] == ["need"]
    assert schema["properties"]["need"]["type"] == "string"


def test_more_turn_lists_what_was_fetched_and_what_is_missing() -> None:
    fetched = [{"tool": "core_equipment_stock", "params": {"type": "MACHINE"}, "status": 200, "rows": 3}]
    text = more_turn("Question: stock and builds?", fetched, "open builds")
    assert text.startswith("Question: stock and builds?")
    assert 'core_equipment_stock {"type": "MACHINE"}' in text and "Still missing: open builds" in text


def test_user_turn_carries_date_access_and_question() -> None:
    now = datetime(2026, 10, 7, 14, 5)
    allowed = user_turn("sales today?", for_user("U1", True, {"U1"}), now)
    channel = user_turn("sales today?", for_user("U1", False, {"U1"}), now)
    other = user_turn("sales today?", for_user("U2", True, {"U1"}), now)
    assert "Wednesday 2026-10-07, 14:05" in allowed and allowed.rstrip().endswith("sales today?")
    assert "allowed" in allowed and "DM" in allowed
    assert "Ask me in a DM for dollar figures" in channel
    assert "not on the sales list" in other


def test_report_gap_tool_shape() -> None:
    schema = REPORT_GAP_TOOL["input_schema"]
    assert REPORT_GAP_TOOL["name"] == "report_gap"
    assert set(schema["required"]) == {"asked", "missing", "would_need"}


def test_planner_marks_each_question_simple_or_full() -> None:
    schema = calls_schema(ENTRIES, False)
    assert schema["properties"]["depth"]["enum"] == ["simple", "full"]
    assert set(schema["required"]) == {"calls", "depth"}
    text = planner_system(ENTRIES, False)[0]["text"]
    assert '"depth"' in text and '"simple"' in text and '"full"' in text


def test_explainer_is_told_times_are_eastern() -> None:
    text = system_prompt()[0]["text"]
    assert "US Eastern" in text and "never UTC" in text
