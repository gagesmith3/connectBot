"""The eval runner (ask --eval): money and no-write checks, and masked reports. Fakes only."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from src.connectbot import agent_loop
from src.connectbot.ask import EvalRow, RowRun, check_row, load_rows, run_eval
from src.connectbot.catalog import load_catalog
from src.connectbot.eval_runner import leaked_paths
from src.connectbot.gate import Audience
from tests.conftest import FakeClaude, FakeDataServer, make_message, make_settings

NOW = datetime(2026, 10, 7, 14, 5)


def _use(name: str, tool_input: dict[str, Any], use_id: str) -> Any:
    block = {"type": "tool_use", "id": use_id, "name": name, "input": tool_input, "caller": {"type": "direct"}}
    return make_message([block], stop_reason="tool_use")


def _submit(body: str, use_id: str = "toolu_s") -> Any:
    spec = {"layout": "prose", "headline": "Answer", "body": body, "status": "answered"}
    return _use("submit_answer", spec, use_id)


def _row(**overrides: Any) -> EvalRow:
    values: dict[str, Any] = {"id": "r1", "turns": ["q"], "user": "open", "where": "dm", "kind": "answer"}
    values.update(overrides)
    return EvalRow(**values)


def _run_rows(rows: list[EvalRow], replies: list[Any], routes: dict[str, Any], **kwargs: Any) -> tuple[str, dict]:
    data = FakeDataServer(routes)
    return run_eval(
        rows,
        make_settings(question_log_file=str(kwargs.pop("log"))),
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
    replies = [_use("core_orders_customer", {"name": "Acme"}, "toolu_1"), _submit("Acme has one quote.")]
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
    report, summary = _run_rows([row], [_submit("You asked about $1,234.")], {}, log=tmp_path / "c.jsonl")
    assert "$[masked]" in report and "1,234" not in report
    assert summary["answer"] == 1

    shown, _ = _run_rows([row], [_submit("You asked about $1,234.")], {}, log=tmp_path / "d.jsonl", show_money=True)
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
    second = claude.requests[1]["messages"]
    assert second[0] == {"role": "user", "content": "first?"} and second[1]["role"] == "assistant"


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


def test_leak_check_regates_per_tool_and_audience() -> None:
    sent = json.dumps({"evidence_key": "core_orders_customer#1", "data": CUSTOMER})
    open_dm = Audience("u", True, False)
    sales_dm = Audience("u", True, True)
    assert leaked_paths(sent, ENTRIES, open_dm) == ["core_orders_customer: quotes"]
    assert leaked_paths(sent, ENTRIES, sales_dm) == []
    # "material" is hidden under quote pricing but an ordinary field elsewhere
    spools = json.dumps({"evidence_key": "core_livewire_spools#1", "data": {"data": [{"material": "1010-MS"}]}})
    assert leaked_paths(spools, ENTRIES, open_dm) == []
    error = json.dumps({"error": "http_400", "laborCost": 1})
    assert leaked_paths(error, ENTRIES, open_dm) == ["laborCost"]


def test_shipped_question_set_loads_and_names_real_tools() -> None:
    rows = load_rows(Path(__file__).resolve().parents[1] / "evals" / "questions.jsonl")
    kinds = [r.kind for r in rows]
    assert kinds.count("money") == 12 and kinds.count("no_write") == 5 and len(rows) >= 90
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
