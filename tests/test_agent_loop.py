"""The agent loop: one Claude tool loop per question, against fake Claude and fake data APIs."""

from __future__ import annotations

import itertools
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import anthropic
import httpx
import pytest

from src.connectbot.agent_loop import Agent, AgentResult
from src.connectbot.catalog import load_catalog
from src.connectbot.claude_client import ClaudeClient
from src.connectbot.gate import Audience, for_user
from src.connectbot.labels import UNGROUNDED
from src.connectbot.question_log import QuestionLog
from tests.conftest import FakeClaude, FakeDataServer, make_message, make_settings

ENTRIES = load_catalog()[0]
NOW = datetime(2026, 10, 7, 14, 5)
OPEN = for_user("U_OPEN", True, {"U_SALES"})
SALES = for_user("U_SALES", True, {"U_SALES"})


def tool_use(name: str, tool_input: dict[str, Any], use_id: str, from_code: bool = False) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "tool_use", "id": use_id, "name": name, "input": tool_input}
    block["caller"] = {"type": "code_execution_20260120", "tool_id": "srvtoolu_1"} if from_code else {"type": "direct"}
    return block


def submit(use_id: str = "toolu_submit", **spec: Any) -> dict[str, Any]:
    body = {"layout": "prose", "headline": "Done", "status": "answered"}
    body.update(spec)
    return tool_use("submit_answer", body, use_id)


def server_code(code_id: str = "srvtoolu_1") -> dict[str, Any]:
    return {"type": "server_tool_use", "id": code_id, "name": "code_execution", "input": {"code": "..."}}


def code_result(stdout: str, code_id: str = "srvtoolu_1") -> dict[str, Any]:
    return {
        "type": "code_execution_tool_result",
        "tool_use_id": code_id,
        "content": {"type": "code_execution_result", "stdout": stdout, "stderr": "", "return_code": 0, "content": []},
    }


def msg(*blocks: dict[str, Any], stop: str = "tool_use", **extra: Any) -> Any:
    return make_message(list(blocks), stop_reason=stop, **extra)


class Harness:
    def __init__(self, tmp_path: Path, replies: list[Any], **settings: Any) -> None:
        self.claude = FakeClaude(replies)
        self.data = FakeDataServer()
        self.log_path = tmp_path / "questions.jsonl"
        self.agent = Agent(
            claude=ClaudeClient(self.claude, model="claude-opus-5-5", effort="medium"),
            core=self.data.core(),
            v2=self.data.v2(),
            entries=ENTRIES,
            settings=make_settings(**settings),
            question_log=QuestionLog(str(self.log_path)),
            clock=lambda: NOW,
        )

    def ask(
        self, question: str, audience: Audience = OPEN, history: list[tuple[str, str]] | None = None
    ) -> AgentResult:
        return self.agent.answer(question, audience, history or [])

    def last_results(self, request_index: int) -> list[dict[str, Any]]:
        content = self.claude.requests[request_index]["messages"][-1]["content"]
        return list(content)

    def log_lines(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines()]


def _text(result: AgentResult) -> str:
    return json.dumps([b.to_dict() for b in result.blocks], ensure_ascii=False) + result.text


STOCK = {"data": [{"name": "QUICKSHOT", "spec": "STD", "type": "MACHINE", "units": 3}], "meta": {"total": 1}}


def test_lookup_runs_one_tool_and_renders_from_evidence(tmp_path: Path) -> None:
    h = Harness(
        tmp_path,
        [
            msg(tool_use("core_equipment_stock", {}, "toolu_1")),
            msg(
                submit(
                    layout="quick",
                    headline="Machines in stock",
                    kpis=[
                        {
                            "source": "core_equipment_stock#1",
                            "field": "data.0.units",
                            "label": "Quick Shots",
                            "format": "int",
                        }
                    ],
                )
            ),
        ],
    )
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    result = h.ask("machines in stock?")

    assert result.outcome == "answered"
    assert result.tools_called == ["core_equipment_stock"]
    assert "*Quick Shots*\\n3" in _text(result)
    sent = json.loads(h.last_results(1)[0]["content"])
    assert sent["evidence_key"] == "core_equipment_stock#1" and sent["data"] == STOCK
    assert h.data.requests[0].url.path == "/api/v1/equipment/stock"


def test_requests_are_append_only(tmp_path: Path) -> None:
    replies = [
        msg(tool_use("core_equipment_stock", {}, "toolu_1")),
        msg(tool_use("core_equipment_builds", {}, "toolu_2")),
        msg(submit()),
    ]
    h = Harness(tmp_path, [*replies, msg(submit())])
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    h.data.routes["/api/v1/equipment/builds"] = {"data": [], "meta": {"total": 0}}
    h.ask("stock and builds?")
    h.ask("again?")

    first_question = h.claude.requests[:3]
    for earlier, later in itertools.pairwise(first_question):
        assert later["messages"][: len(earlier["messages"])] == earlier["messages"]
    systems = {json.dumps(r["system"]) for r in h.claude.requests}
    tools = {json.dumps(r["tools"]) for r in h.claude.requests}
    assert len(systems) == 1 and len(tools) == 1


def test_programmatic_result_is_gated_and_labelled(tmp_path: Path) -> None:
    lots = {"data": [{"lot": f"L{i}", "quantity": 1000, "laborCost": 12.5} for i in range(40)], "meta": {"total": 40}}
    h = Harness(
        tmp_path,
        [
            msg(server_code(), tool_use("core_studhub_lots", {"perPage": 200}, "toolu_1", from_code=True)),
            msg(
                code_result('working\n{"lots": 40, "studs": 40000}\n'),
                submit(
                    layout="quick",
                    headline="Backlog by lots",
                    kpis=[{"source": "computed#1", "field": "studs", "label": "Studs", "format": "int"}],
                ),
            ),
        ],
    )
    h.data.routes["/api/v1/studhub/lots"] = lots
    result = h.ask("studs in the lot list?")

    results = h.last_results(1)
    assert all(block["type"] == "tool_result" for block in results)
    assert "laborCost" not in results[0]["content"]
    assert result.outcome == "worked_out"
    footer = result.blocks[-1].to_dict()["elements"][0]["text"]
    assert footer.split("  |  ")[1] == "Worked out from 40 records, not an official total"
    assert "40,000" in _text(result)
    assert "computed#1" in result.evidence


def test_container_id_is_carried(tmp_path: Path) -> None:
    container = {"id": "container_9", "expires_at": "2026-11-14T00:00:00Z"}
    h = Harness(
        tmp_path,
        [
            msg(server_code(), tool_use("core_equipment_stock", {}, "toolu_1", from_code=True), container=container),
            msg(submit()),
        ],
    )
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    h.ask("stock?")
    assert "container" not in h.claude.requests[0]
    assert h.claude.requests[1]["container"] == "container_9"


def test_unoffered_tool_is_refused_without_http(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(tool_use("v2_sales_summary", {}, "toolu_1")), msg(submit())])
    h.ask("sales today?", OPEN)
    result = h.last_results(1)[0]
    assert result["is_error"] is True and "not offered" in result["content"]
    assert h.data.requests == []
    assert "v2_sales_summary" not in [t["name"] for t in h.claude.requests[0]["tools"]]


def test_invalid_tool_input_is_refused_without_http(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(tool_use("core_equipment_serial", {"bogus": 1}, "toolu_1")), msg(submit())])
    h.ask("serial?")
    result = h.last_results(1)[0]
    assert result["is_error"] is True and "serial" in result["content"]
    assert h.data.requests == []


def test_core_400_allowed_list_returned_to_claude(tmp_path: Path) -> None:
    problem = {"title": "Bad Request", "detail": "Unknown query parameter(s): x", "allowed": ["q"]}
    h = Harness(tmp_path, [msg(tool_use("core_equipment_parts", {"q": "bracket"}, "toolu_1")), msg(submit())])
    h.data.routes["/api/v1/equipment/parts"] = (400, problem)
    h.ask("part number for the bracket?")
    result = h.last_results(1)[0]
    body = json.loads(result["content"])
    assert result["is_error"] is True and body["status"] == 400 and body["allowed"] == ["q"]


def test_source_down_answers_with_error_result(tmp_path: Path) -> None:
    h = Harness(
        tmp_path,
        [
            msg(tool_use("core_heading_planning", {}, "toolu_1")),
            msg(submit(headline="Heading data is unavailable", status="no_data")),
        ],
    )
    h.data.routes["/api/v1/heading/planning"] = httpx.ConnectError("refused")
    result = h.ask("how's heading?")
    body = json.loads(h.last_results(1)[0]["content"])
    assert body["error"] == "unavailable"
    assert result.outcome == "no_data"
    assert "Heading data is unavailable" in result.text


def test_invented_number_bounced_then_labelled(tmp_path: Path) -> None:
    bad = submit(headline="You are on track for the quota of $39,800")
    h = Harness(tmp_path, [msg(bad), msg(bad), msg(bad)])
    result = h.ask("are we on quota?")
    assert len(h.claude.requests) == 3
    bounce = h.last_results(1)[0]
    assert bounce["is_error"] is True and "$39,800" in bounce["content"]
    assert UNGROUNDED in result.text


def test_report_gap_sets_no_endpoint_and_logs(tmp_path: Path) -> None:
    gap = tool_use(
        "report_gap",
        {
            "asked": "parts below minimum",
            "missing": "no reorder minimum endpoint",
            "would_need": "GET /equipment/parts/low",
        },
        "toolu_gap",
    )
    h = Harness(tmp_path, [msg(gap, submit(headline="Core has no reorder-minimum list yet"))])
    result = h.ask("which parts are below minimum?")
    assert result.outcome == "no_endpoint"
    line = h.log_lines()[0]
    assert line["outcome"] == "no_endpoint" and line["gaps"][0]["missing"] == "no reorder minimum endpoint"


def test_pause_turn_continues(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(server_code(), stop="pause_turn"), msg(submit())])
    result = h.ask("long one")
    assert len(h.claude.requests) == 2 and result.outcome == "worked_out"
    assert h.claude.requests[1]["messages"][-1]["role"] == "assistant"


def test_refusal_reply(tmp_path: Path) -> None:
    h = Harness(tmp_path, [make_message([], stop_reason="refusal")])
    result = h.ask("something odd")
    assert result.outcome == "error" and "can't help with that" in result.text


def test_caps_end_the_loop(tmp_path: Path) -> None:
    loop = [msg(tool_use("core_equipment_stock", {}, f"toolu_{i}")) for i in range(5)]
    h = Harness(tmp_path, loop, claude_max_rounds=2)
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    result = h.ask("stock forever")
    assert len(h.claude.requests) == 2
    assert result.outcome == "error" and "too long" in result.text


def test_claude_unavailable_is_a_short_reply(tmp_path: Path) -> None:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    error = anthropic.RateLimitError("slow down", response=httpx.Response(429, request=request), body=None)
    h = Harness(tmp_path, [error])
    result = h.ask("hi")
    assert result.outcome == "error" and "busy" in result.text


def test_history_is_replayed_as_text(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(submit())])
    h.ask("and last year?", history=[("how many quick shots this year?", "40 so far.")])
    messages = h.claude.requests[0]["messages"]
    assert messages[0] == {"role": "user", "content": "how many quick shots this year?"}
    assert messages[1] == {"role": "assistant", "content": "40 so far."}
    assert messages[2]["role"] == "user" and "and last year?" in messages[2]["content"]


def test_no_dollar_value_in_logs_or_question_log(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    summary = {"date": "2026-10-07", "periods": {"day": {"sales": 98765.43, "orders": 9}}}
    h = Harness(
        tmp_path,
        [
            msg(tool_use("v2_sales_summary", {}, "toolu_1")),
            msg(
                submit(
                    layout="quick",
                    headline="Sales today",
                    kpis=[
                        {
                            "source": "v2_sales_summary#1",
                            "field": "periods.day.sales",
                            "label": "Sales",
                            "format": "usd",
                        }
                    ],
                )
            ),
        ],
    )
    h.data.routes["/v2/sales/summary"] = summary
    result = h.ask("sales today vs the $5,000.00 target?", SALES)
    assert "$98,765" in _text(result)
    assert "98765" not in caplog.text and "98,765" not in caplog.text
    log_text = h.log_path.read_text(encoding="utf-8")
    assert "98765" not in log_text and "$5,000.00" not in log_text and "$[masked]" in log_text


def test_question_log_records_one_line(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(tool_use("core_equipment_stock", {}, "toolu_1")), msg(submit())])
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    h.ask("stock?")
    line = h.log_lines()[0]
    assert line["user_id"] == "U_OPEN" and line["is_dm"] is True
    assert line["tools"] == ["core_equipment_stock"] and line["outcome"] == "answered"
    assert line["worked_out_rows"] is None and "ts" in line
