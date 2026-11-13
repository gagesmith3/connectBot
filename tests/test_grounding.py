"""ungrounded_numbers: a number in the headline or body must be in the evidence."""

from __future__ import annotations

from typing import Any

from src.connectbot.answer_spec import AnswerSpec, Section
from src.connectbot.grounding import ungrounded_numbers
from tests.conftest import as_evidence, make_evidence

SALES = {"periods": {"day": {"sales": 6500.92, "orders": 14, "priorYear": {"changePct": -12.4}}}}
HEADING = {"data": [{"actualStuds": 1234567, "plan": {"percentOfPlan": 91.24}, "ratio": 0.153}]}


def _check(text: str, evidence: dict[str, Any], question: str = "how are we doing?") -> list[str]:
    spec = AnswerSpec(layout="prose", headline=text)
    return ungrounded_numbers(spec, as_evidence(evidence), question)


def test_invented_number_is_ungrounded() -> None:
    assert _check("You are tracking toward a quota of $39,800", {"v2_sales_summary#1": SALES}) == ["$39,800"]


def test_exact_number_grounds() -> None:
    assert _check("14 orders so far today", {"v2_sales_summary#1": SALES}) == []


def test_rounded_and_scaled_numbers_ground() -> None:
    assert _check("1.2M studs, 91% of plan", {"v2_heading_totals#1": HEADING}) == []
    assert _check("1,234,567 studs", {"v2_heading_totals#1": HEADING}) == []
    assert _check("about 1,235K studs", {"v2_heading_totals#1": HEADING}) == []
    assert _check("15.3% of the backlog", {"v2_heading_totals#1": HEADING}) == []
    assert _check("$6,501 sold", {"v2_sales_summary#1": SALES}) == []


def test_sign_does_not_matter() -> None:
    assert _check("down 12.4% on last year", {"v2_sales_summary#1": SALES}) == []


def test_exemptions() -> None:
    evidence = {"v2_heading_totals#1": HEADING}
    assert _check("SP21-3 led in 2025; top 3 headers; 1/4-20 and 1010-MS lots", evidence) == []
    assert _check("Since Nov 13 at 2:05 PM", evidence) == []
    assert _check("the 500 you asked about", evidence, question="price 500 studs") == []


def test_computed_evidence_grounds() -> None:
    evidence = {"computed#1": make_evidence("computed#1", {"studsToTrim": 482000}, tool="code_execution")}
    assert _check("482,000 studs to trim", evidence) == []


def test_numeric_strings_in_evidence_ground() -> None:
    assert _check("1,643 serials", {"core_equipment_serials#1": {"meta": {"total": "1643"}}}) == []


def test_sections_and_body_are_checked() -> None:
    spec = AnswerSpec(
        layout="rundown",
        headline="Morning",
        body="Backlog 999 lots",
        sections=[Section(title="Heading", headline="77777 studs")],
    )
    assert ungrounded_numbers(spec, as_evidence({"v2_heading_totals#1": HEADING}), "rundown") == ["999", "77777"]


def test_odd_evidence_values_never_crash_the_check() -> None:
    weird = {
        "inf": "Infinity",
        "nan": "NaN",
        "barcode": "123456789012345678901234567890123",
        "huge": 1e40,
        "tiny": 1e-30,
        "units": 1234,
    }
    spec = AnswerSpec(layout="prose", headline="", body="We have 1,234 units; about 99.5% done.")
    assert ungrounded_numbers(spec, as_evidence({"x#1": weird}), "how many?") == ["99.5%"]
