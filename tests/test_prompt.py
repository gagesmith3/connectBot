"""The system prompt (rules, then the map) and the per-question user turn."""

from __future__ import annotations

from datetime import datetime

from src.connectbot.gate import for_user
from src.connectbot.prompt import REPORT_GAP_TOOL, system_prompt, user_turn
from src.connectbot.sign import load_sign_catalog


def _rules(sign: bool = False) -> str:
    return str(system_prompt("THE MAP", load_sign_catalog() if sign else None)[0]["text"])


def test_system_prompt_is_rules_then_map() -> None:
    blocks = system_prompt("THE MAP")
    assert [b["type"] for b in blocks] == ["text", "text"]
    assert blocks[1]["text"] == "THE MAP" and "THE MAP" not in blocks[0]["text"]
    assert system_prompt("THE MAP") == system_prompt("THE MAP")


def test_rules_carry_the_facts_and_no_date_user_or_tool_list() -> None:
    text = _rules()
    for phrase in (
        "2025-01-21",
        "2025-01-24",
        "2026-04-01",
        "2015",
        "no sales target or quota",
        "can only read",
        "in the same step",
        "Read the map",
    ):
        assert phrase in text, phrase
    assert "2026-10-07" not in text and "U_" not in text
    assert "core_equipment_stock#1" in text  # the one example of a result key
    assert "v2_sales_summary" not in text and "Not for:" not in text


def test_rules_name_the_two_finishing_tools_and_not_the_old_ones() -> None:
    text = _rules()
    assert "submit_answer" in text and "report_gap" in text
    assert "fetch_more" not in text and '"depth"' not in text and "planner" not in text.lower()


def test_rules_forbid_arithmetic_and_invented_figures() -> None:
    text = _rules()
    assert "Never add, subtract, average" in text and "side by side" in text
    assert "Never estimate, recall or invent a number" in text


def test_rules_say_to_stop_at_the_limit_and_to_retry_a_failed_call_once() -> None:
    text = _rules()
    assert "last round" in text and "answer with what you have" in text
    assert "try once more" in text


def test_sign_rules_only_when_a_sign_is_configured() -> None:
    with_sign, without = _rules(sign=True), _rules()
    assert "set_sign" in with_sign and "[sign#1]" in with_sign and "Halloween" in with_sign
    assert "once per question" in with_sign
    assert "set_sign" not in without and "Halloween" not in without
    assert "not set up to control it" in without


def test_rules_say_times_are_eastern() -> None:
    assert "US Eastern" in _rules() and "never UTC" in _rules()


def test_user_turn_carries_date_access_and_question() -> None:
    now = datetime(2026, 10, 7, 14, 5)
    allowed = user_turn("sales today?", for_user("U1", True, {"U1"}), now)
    channel = user_turn("sales today?", for_user("U1", False, {"U1"}), now)
    other = user_turn("sales today?", for_user("U2", True, {"U1"}), now)
    assert "Wednesday 2026-10-07, 14:05" in allowed and allowed.rstrip().endswith("sales today?")
    assert "allowed" in allowed and "DM" in allowed
    assert "Ask me in a DM for dollar figures" in channel
    assert "not on the sales list" in other


def test_user_turn_carries_earlier_exchanges() -> None:
    now = datetime(2026, 10, 7, 14, 5)
    text = user_turn("and last year?", for_user("U1", True, set()), now, [("quick shots this year?", "40 so far.")])
    assert "Q: quick shots this year?\nA: 40 so far." in text and text.endswith("Question: and last year?")


def test_report_gap_tool_shape() -> None:
    schema = REPORT_GAP_TOOL["input_schema"]
    assert REPORT_GAP_TOOL["name"] == "report_gap"
    assert set(schema["required"]) == {"asked", "missing", "would_need"}
