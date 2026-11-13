"""The system prompt and the per-question user turn."""

from __future__ import annotations

from datetime import datetime

from src.connectbot.catalog import load_catalog
from src.connectbot.gate import for_user
from src.connectbot.prompt import REPORT_GAP_TOOL, system_prompt, user_turn

ENTRIES = load_catalog()[0]


def test_system_prompt_has_no_date_and_states_rules() -> None:
    text = system_prompt(ENTRIES, audience_sales=False)[0]["text"]
    for phrase in (
        "submit_answer",
        "report_gap",
        "code execution",
        "last line",
        "2025-01-21",
        "2025-01-24",
        "2026-04-01",
        "2015",
        "no sales target or quota",
        "cannot change",
    ):
        assert phrase in text, phrase
    assert "2026-10-07" not in text and "U_" not in text


def test_system_prompt_is_stable_per_audience() -> None:
    assert system_prompt(ENTRIES, False) == system_prompt(list(reversed(ENTRIES)), False)
    open_text = system_prompt(ENTRIES, False)[0]["text"]
    sales_text = system_prompt(ENTRIES, True)[0]["text"]
    assert "- Equipment:" in open_text and "- Sales:" in open_text
    assert sales_text.startswith(open_text.split("What the tools cover:")[0])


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
