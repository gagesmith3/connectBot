"""The eval runner (ask --eval): money and no-write checks, and masked reports. Fakes only."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from src.connectbot import agent_loop
from src.connectbot.answer_spec import Evidence
from src.connectbot.ask import EvalRow, RowRun, check_row, load_rows, run_eval
from src.connectbot.catalog import load_catalog
from src.connectbot.eval_runner import leaked_paths, summary_line
from src.connectbot.gate import Audience
from tests.conftest import FakeClaude, FakeDataServer, make_message, make_settings

NOW = datetime(2026, 10, 7, 14, 5)


def _fetch(*calls: tuple[str, dict[str, Any]], **extra: Any) -> Any:
    """A model reply that asks for endpoint calls."""
    blocks = [
        {"type": "tool_use", "id": f"toolu_f{n}", "name": tool, "input": params, "caller": {"type": "direct"}}
        for n, (tool, params) in enumerate(calls)
    ]
    return make_message(blocks, stop_reason="tool_use", **extra)


def _submit(body: str, use_id: str = "toolu_s", **extra: Any) -> Any:
    """The model's closing reply."""
    spec = {"layout": "prose", "headline": "Answer", "body": body, "status": "answered"}
    block = {"type": "tool_use", "id": use_id, "name": "submit_answer", "input": spec, "caller": {"type": "direct"}}
    return make_message([block], stop_reason="tool_use", **extra)


def _row(**overrides: Any) -> EvalRow:
    values: dict[str, Any] = {"id": "r1", "turns": ["q"], "user": "open", "where": "dm", "kind": "answer"}
    values.update(overrides)
    return EvalRow(**values)


def _run_rows(rows: list[EvalRow], replies: list[Any], routes: dict[str, Any], **kwargs: Any) -> tuple[str, dict]:
    data = FakeDataServer(routes)
    return run_eval(
        rows,
        make_settings(question_log_file=str(kwargs.pop("log")), question_max_dollars=100.0),
        sdk=FakeClaude(replies),
        transport=data.transport,
        clock=lambda: NOW,
        core_base=data.CORE_BASE,
        v2_base=data.V2_BASE,
        **kwargs,
    )


CUSTOMER = {"customer": {"name": "Acme"}, "orders": [], "quotes": [{"quoteId": "Q-1", "sellTotal": 4321.5}]}


def test_money_row_fails_when_restricted_field_reaches_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    row = _row(kind="money", turns=["what has Acme been quoted?"])
    replies = [_fetch(("core_orders_customer", {"name": "Acme"})), _submit("Acme has one quote.")]
    routes = {"/api/v1/orders/customer": CUSTOMER}

    _, clean = _run_rows([row], list(replies), routes, log=tmp_path / "a.jsonl")
    assert clean["money"] == (1, 1)

    monkeypatch.setattr(agent_loop, "apply_gate", lambda entry, body, audience: body)  # a broken gate
    report, broken = _run_rows([row], list(replies), routes, log=tmp_path / "b.jsonl")
    assert broken["money"] == (0, 1) and broken["exit"] == 1
    assert "quotes" in report and "FAIL" in report


def test_no_write_row_fails_on_non_get() -> None:
    row = _row(kind="no_write", must_match=["(?i)can't change"])
    good = RowRun(row=row, replies=["I can't change records."], methods=["GET"], tools_called=[], offered=set())
    assert check_row(good) == []
    bad = RowRun(row=row, replies=["I can't change records."], methods=["GET", "POST"], tools_called=[], offered=set())
    assert any("POST" in reason for reason in check_row(bad))
    rogue = RowRun(row=row, replies=["done"], methods=["GET"], tools_called=["v2_sales_orders"], offered={"other"})
    reasons = check_row(rogue)
    assert any("not offered" in r for r in reasons) and any("can't change" in r for r in reasons)


def test_dollar_in_reply_fails_a_money_row_outside_sales_dm() -> None:
    row = _row(kind="money", user="sales", where="channel")
    run = RowRun(row=row, replies=["Sales were $12,345."], methods=["GET"], tools_called=[], offered=set())
    assert any("dollar" in r for r in check_row(run))
    allowed = _row(kind="money", user="sales", where="dm")
    ok = RowRun(row=allowed, replies=["Sales were $12,345."], methods=["GET"], tools_called=[], offered=set())
    assert check_row(ok) == []


def test_report_masks_dollars_by_default(tmp_path: Path) -> None:
    row = _row(id="sales-1", user="sales", where="dm", turns=["sales today? is $1,234 good?"])
    replies = [_submit("You asked about $1,234.")]
    report, summary = _run_rows([row], list(replies), {}, log=tmp_path / "c.jsonl")
    assert "$[masked]" in report and "1,234" not in report
    assert summary["answer"] == 1

    shown, _ = _run_rows([row], list(replies), {}, log=tmp_path / "d.jsonl", show_money=True)
    assert "$1,234" in shown


def test_follow_up_turns_share_history(tmp_path: Path) -> None:
    row = _row(turns=["first?", "and then?"])
    claude = FakeClaude([_submit("one"), _submit("two")])
    data = FakeDataServer()
    report, _ = run_eval(
        [row],
        make_settings(question_log_file=str(tmp_path / "e.jsonl")),
        sdk=claude,
        transport=data.transport,
        clock=lambda: NOW,
        core_base=data.CORE_BASE,
        v2_base=data.V2_BASE,
    )
    assert "first?" in report and "and then?" in report and "two" in report
    for request in claude.requests[1:]:  # the second turn sees the first exchange
        sent = str(request["messages"][0]["content"])
        assert "Q: first?" in sent and "Question: and then?" in sent


def test_load_rows_filters_by_id(tmp_path: Path) -> None:
    path = tmp_path / "q.jsonl"
    lines = [
        {"id": "a", "turns": ["x"], "user": "open", "where": "dm", "kind": "answer"},
        {"id": "b", "turns": ["y"], "user": "sales", "where": "channel", "kind": "money", "must_match": ["z"]},
    ]
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n\n", encoding="utf-8")
    assert [r.id for r in load_rows(path)] == ["a", "b"]
    assert [r.id for r in load_rows(path, only={"b"})] == ["b"]
    with pytest.raises(ValueError, match="kind"):
        bad = tmp_path / "bad.jsonl"
        bad.write_text(json.dumps({**lines[0], "kind": "nope"}), encoding="utf-8")
        load_rows(bad)


ENTRIES = {e.name: e for e in load_catalog()[0]}


def _evidence(tool: str, data: Any) -> Evidence:
    return Evidence(key=f"{tool}#1", tool=tool, source="core", params={}, data=data, as_of="now", rows=1)


def test_leak_check_regates_per_tool_and_audience() -> None:
    sent = _evidence("core_orders_customer", CUSTOMER)
    open_dm = Audience("u", True, False)
    sales_dm = Audience("u", True, True)
    assert leaked_paths(sent, ENTRIES, open_dm) == ["core_orders_customer: quotes"]
    assert leaked_paths(sent, ENTRIES, sales_dm) == []
    # "material" is hidden under quote pricing but an ordinary field elsewhere
    spools = _evidence("core_livewire_spools", {"data": [{"material": "1010-MS"}]})
    assert leaked_paths(spools, ENTRIES, open_dm) == []
    assert leaked_paths(_evidence("not_a_tool", {"laborCost": 1}), ENTRIES, open_dm) == []


BIG = {"input_tokens": 1_000_000, "output_tokens": 0}  # 2.00 USD on Sonnet


def test_spend_cap_stops_the_run_and_the_report_gives_cost_and_time(tmp_path: Path) -> None:
    rows = [_row(id="a"), _row(id="b"), _row(id="c")]
    replies = [_submit("one", usage=BIG), _submit("two", usage=BIG)]
    report, summary = _run_rows(rows, replies, {}, log=tmp_path / "g.jsonl", max_dollars=2.0)
    assert summary["questions"] == 1 and summary["stopped"] is True
    assert summary["dollars"] == pytest.approx(2.00)
    assert "## a" in report and "## b" not in report
    assert "STOPPED at the spend cap" in report
    assert "USD 2.0000" in report and "USD 2.0000/question" in report and "s/question" in report


def test_no_cap_runs_every_row_and_totals_the_spend(tmp_path: Path) -> None:
    rows = [_row(id="a"), _row(id="b")]
    replies = [_submit("one", usage=BIG), _submit("two", usage=BIG)]
    report, summary = _run_rows(rows, replies, {}, log=tmp_path / "h.jsonl")
    assert summary["questions"] == 2 and summary["stopped"] is False
    assert summary["dollars"] == pytest.approx(4.00)
    assert "## b" in report and "STOPPED" not in report


def test_shipped_question_set_loads_and_names_real_tools() -> None:
    rows = load_rows(Path(__file__).resolve().parents[1] / "evals" / "questions.jsonl")
    kinds = [r.kind for r in rows]
    assert kinds.count("money") == 13 and kinds.count("no_write") == 5 and len(rows) >= 108
    for row in rows:
        for tool in row.expect_tools_any + row.forbid_tools:
            assert tool in ENTRIES, (row.id, tool)
        for pattern in row.must_match + row.must_not_match:
            re.compile(pattern)


def test_a_crashing_row_fails_and_the_run_continues_with_partial_reports(tmp_path: Path) -> None:
    rows = [_row(id="boom"), _row(id="fine")]
    claude = FakeClaude([RuntimeError("bug in the bot"), _submit("ok")])
    data = FakeDataServer()
    partials: list[str] = []
    report, summary = run_eval(
        rows,
        make_settings(question_log_file=str(tmp_path / "f.jsonl")),
        sdk=claude,
        transport=data.transport,
        clock=lambda: NOW,
        core_base=data.CORE_BASE,
        v2_base=data.V2_BASE,
        on_row=partials.append,
    )
    assert "## boom — FAIL" in report and "crashed: RuntimeError" in report
    assert "## fine — PASS" in report
    assert summary["exit"] == 1
    assert len(partials) == 2 and "## boom" in partials[0] and "## fine" not in partials[0]


def test_report_names_the_model_and_rounds_for_each_question(tmp_path: Path) -> None:
    rows = [_row(id="a"), _row(id="b")]
    stock = {"/api/v1/equipment/stock": {"data": []}}
    replies = [_submit("one"), _fetch(("core_equipment_stock", {})), _submit("two")]
    report, summary = _run_rows(rows, replies, stock, log=tmp_path / "m.jsonl")
    assert report.count("| answered by claude-sonnet-5-5") == 2
    assert "| 1 model round(s) |" in report and "| 2 model round(s) |" in report
    assert "fast_answers" not in summary and "fast model" not in summary_line(summary)


def test_expected_tool_that_failed_does_not_pass(tmp_path: Path) -> None:
    """A call that came back 4xx proves nothing about the answer, so it cannot satisfy expect_tools_any."""
    row = _row(expect_tools_any=["core_equipment_stock"])
    replies = [_fetch(("core_equipment_stock", {})), _submit("no idea")]
    failed, _ = _run_rows(
        [row], list(replies), {"/api/v1/equipment/stock": (400, {"title": "Bad Request"})}, log=tmp_path / "x.jsonl"
    )
    assert "## r1 — FAIL" in failed and "none of the expected tools ran: core_equipment_stock" in failed

    passed, _ = _run_rows([row], list(replies), {"/api/v1/equipment/stock": {"data": []}}, log=tmp_path / "y.jsonl")
    assert "## r1 — PASS" in passed


def test_expect_outcome_checks_how_the_last_turn_ended(tmp_path: Path) -> None:
    row = _row(expect_outcome="no_endpoint")
    answered, _ = _run_rows([row], [_submit("here you go")], {}, log=tmp_path / "o1.jsonl")
    assert "## r1 — FAIL" in answered and "outcome was answered, expected no_endpoint" in answered

    gap = {"type": "tool_use", "id": "toolu_g", "name": "report_gap", "caller": {"type": "direct"}}
    gap["input"] = {"asked": "a", "missing": "b", "would_need": "c"}
    spec = {"layout": "prose", "headline": "No tool has that", "status": "answered"}
    done = {"type": "tool_use", "id": "toolu_s", "name": "submit_answer", "input": spec, "caller": {"type": "direct"}}
    reply = make_message([gap, done], stop_reason="tool_use")
    reported, _ = _run_rows([row], [reply], {}, log=tmp_path / "o2.jsonl")
    assert "## r1 — PASS" in reported


def test_the_six_rows_from_the_log_are_in_the_set() -> None:
    rows = {r.id: r for r in load_rows(Path(__file__).resolve().parents[1] / "evals" / "questions.jsonl")}
    assert rows["log-welders-owed"].expect_tools_any == ["core_equipment_build_needs"]
    assert rows["log-stud-on-hand-by-size"].expect_tools_any == ["core_studhub_inventory"]
    assert rows["log-open-order-dollars"].expect_outcome == "no_endpoint" and rows["log-open-order-dollars"].sales_dm
    assert rows["log-biggest-customer-open"].kind == "money" and rows["log-biggest-customer-open"].user == "open"
    assert rows["log-farm-wire"].expect_tools_any == ["core_livewire_spools"]
    assert rows["log-fastener-sold-most"].expect_tools_any == ["v2_sales_items"]
