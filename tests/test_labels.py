"""footer_lines: labels the bot adds itself, from the evidence the answer used."""

from __future__ import annotations

from datetime import date
from typing import Any

from src.connectbot.answer_spec import AnswerSpec, Kpi
from src.connectbot.labels import (
    NO_QUOTA,
    QUOTES_COMPLETE,
    RECORDS_START,
    SALES_SPLIT,
    SO_FAR,
    UNGROUNDED,
    footer_lines,
)
from tests.conftest import as_evidence, make_evidence

TODAY = date(2026, 10, 7)


def _lines(
    evidence: dict[str, Any],
    question: str = "q",
    worked_out_rows: int | None = None,
    ungrounded: bool = False,
    spec: AnswerSpec | None = None,
) -> list[str]:
    spec = spec or AnswerSpec(layout="prose", headline="x")
    return footer_lines(spec, as_evidence(evidence), question, worked_out_rows, ungrounded, TODAY)


def test_nothing_to_say() -> None:
    assert _lines({"core_equipment_stock#1": {"data": []}}) == []


def test_worked_out_label_first() -> None:
    lines = _lines({"v2_heading_totals#1": {"data": [{"provisionalDays": 1}]}}, worked_out_rows=312, ungrounded=True)
    assert lines[0] == "Worked out from 312 records, not an official total"
    assert lines[1] == UNGROUNDED
    assert SO_FAR in lines


def test_worked_out_without_records() -> None:
    assert _lines({}, worked_out_rows=0) == ["Worked out in code, not an official total"]


def test_provisional_period_adds_so_far() -> None:
    evidence = {"v2_heading_summary#1": {"periods": {"day": {"provisionalDays": 1, "daysStored": 1}}}}
    assert _lines(evidence) == [SO_FAR]
    closed = {"v2_heading_summary#1": {"periods": {"day": {"provisionalDays": 0, "daysStored": 1}}}}
    assert _lines(closed) == []


def test_core_planning_today_adds_so_far() -> None:
    today = make_evidence("core_heading_planning#1", {"plan": {}}, params={})
    past = make_evidence("core_heading_planning#2", {"plan": {}}, params={"date": "2026-10-01"})
    assert _lines({"core_heading_planning#1": today}) == [SO_FAR]
    assert _lines({"core_heading_planning#2": past}) == []
    assert _lines(
        {"core_heading_planning#3": make_evidence("core_heading_planning#3", {}, params={"date": "2026-10-07"})}
    ) == [SO_FAR]


def test_sales_split_adds_definition_line() -> None:
    assert _lines({"v2_sales_summary#1": {"periods": {}}}) == [SALES_SPLIT]
    assert _lines({"v2_sales_equipment#1": {"data": []}}) == [SALES_SPLIT]
    by_category = make_evidence("v2_sales_customers#1", {"data": []}, params={"category": "STUD"})
    assert _lines({"v2_sales_customers#1": by_category}) == [SALES_SPLIT]
    assert _lines({"v2_sales_orders#1": {"data": []}}) == []


def test_records_start_line() -> None:
    evidence = {"v2_sales_totals#1": {"data": [], "meta": {"from": "2014-01-01", "recordsFrom": "2015-01-02"}}}
    assert RECORDS_START.format(date="2015-01-02") in _lines(evidence)
    inside = {"v2_sales_orders#1": {"data": [], "meta": {"from": "2016-01-01", "recordsFrom": "2015-01-02"}}}
    assert _lines(inside) == []


def test_quotes_complete_line() -> None:
    evidence = {
        "v2_sales_quote_totals#1": {"data": [], "meta": {"from": "2026-01-01", "quotesCompleteFrom": "2026-04-01"}}
    }
    assert _lines(evidence) == [QUOTES_COMPLETE.format(date="2026-04-01")]
    summary = {"v2_sales_summary#1": {"quotesCompleteFrom": "2026-04-01", "periods": {"ytd": {"from": "2026-01-01"}}}}
    assert QUOTES_COMPLETE.format(date="2026-04-01") in _lines(summary)


def test_quota_question_adds_no_quota_line() -> None:
    evidence = {"v2_sales_orders#1": {"data": []}}
    assert _lines(evidence, question="how are we doing vs quota?") == [NO_QUOTA]
    assert _lines(evidence, question="sales targets this month") == [NO_QUOTA]
    assert (
        _lines(
            {"core_heading_planning#1": make_evidence("core_heading_planning#1", {}, params={"date": "2026-10-01"})},
            question="will we hit goal?",
        )
        == []
    )


def test_only_evidence_the_answer_used_counts() -> None:
    evidence = {
        "v2_heading_summary#1": {"periods": {"day": {"provisionalDays": 1}}},
        "core_equipment_stock#1": {"data": [{"units": 3}]},
    }
    spec = AnswerSpec(
        layout="quick",
        headline="x",
        kpis=[Kpi(source="core_equipment_stock#1", field="data.0.units", label="u", format="int")],
    )
    assert _lines(evidence, spec=spec) == []
