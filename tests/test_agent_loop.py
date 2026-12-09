"""The agent: one Claude conversation that calls endpoints as tools, reads the gated
results and answers. Fakes only."""

from __future__ import annotations

import itertools
import json
import logging
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import pytest

from src.connectbot import agent_loop
from src.connectbot.agent_loop import Agent, AgentResult
from src.connectbot.catalog import load_catalog
from src.connectbot.claude_client import ClaudeClient
from src.connectbot.gate import Audience, for_user
from src.connectbot.labels import UNGROUNDED
from src.connectbot.question_log import QuestionLog
from tests.conftest import FakeClaude, FakeDataServer, make_message, make_settings, text_message

ENTRIES = load_catalog()[0]
NOW = datetime(2026, 10, 7, 14, 5)
OPEN = for_user("U_OPEN", True, {"U_SALES"})
SALES = for_user("U_SALES", True, {"U_SALES"})
STOCK = {"data": [{"name": "QUICKSHOT", "spec": "STD", "type": "MACHINE", "units": 3}], "meta": {"total": 1}}
BUILDS = {"data": [{"ref": "B1"}], "meta": {"total": 1}}
REPAIRS = {"data": [{"ref": "EREP-242", "customer": "SHILO"}], "meta": {"total": 1}}
HEADERS = {"data": [{"name": "NATIONAL_3"}], "meta": {"total": 1}}
USAGE = {"input_tokens": 1000, "output_tokens": 100, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
ROUND_DOLLARS = (1000 * 2.0 + 100 * 10.0) / 1_000_000  # one Sonnet round at USAGE


def call(use_id: str, tool: str, **params: Any) -> dict[str, Any]:
    return {"type": "tool_use", "id": use_id, "name": tool, "input": params}


def submit(use_id: str = "toolu_submit", **spec: Any) -> dict[str, Any]:
    body = {"layout": "prose", "headline": "Done", "status": "answered"}
    body.update(spec)
    return call(use_id, "submit_answer", **body)


def gap(use_id: str = "toolu_gap") -> dict[str, Any]:
    return call(use_id, "report_gap", asked="a", missing="b", would_need="c")


def msg(*blocks: dict[str, Any], stop: str = "tool_use") -> Any:
    return make_message(list(blocks), stop_reason=stop, usage=USAGE)


class Harness:
    def __init__(self, tmp_path: Path, replies: list[Any], **settings: Any) -> None:
        self.claude = FakeClaude(replies)
        self.data = FakeDataServer()
        self.data.routes["/api/v1/equipment/stock"] = STOCK
        self.data.routes["/api/v1/equipment/builds"] = BUILDS
        self.data.routes["/api/v1/equipment/repairs"] = REPAIRS
        self.data.routes["/api/v1/heading/headers"] = HEADERS
        self.log_path = tmp_path / "questions.jsonl"
        self.agent = Agent(
            claude=ClaudeClient(self.claude, model="claude-sonnet-5-5", effort="medium"),
            core=self.data.core(),
            v2=self.data.v2(),
            entries=ENTRIES,
            settings=make_settings(**settings),
            question_log=QuestionLog(str(self.log_path)),
            clock=lambda: NOW,
            map_text="THE MAP",
        )

    def ask(
        self, question: str, audience: Audience = OPEN, history: list[tuple[str, str]] | None = None
    ) -> AgentResult:
        return self.agent.answer(question, audience, history or [])

    def results(self, request_index: int) -> list[dict[str, Any]]:
        """The tool results (and any closing text) the bot sent before Claude request N."""
        return list(self.claude.requests[request_index]["messages"][-1]["content"])

    def result(self, request_index: int, position: int = 0) -> dict[str, Any]:
        return self.results(request_index)[position]

    def paths(self) -> list[str]:
        return [r.url.path for r in self.data.requests]

    def log_lines(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines()]


def _text(result: AgentResult) -> str:
    return json.dumps([b.to_dict() for b in result.blocks], ensure_ascii=False) + result.text


KPI = {"source": "core_equipment_stock#1", "field": "data.0.units", "label": "Quick Shots", "format": "int"}
STOCK_CALL = call("toolu_1", "core_equipment_stock")
ANSWER = msg(submit(layout="quick", headline="In stock", kpis=[KPI]))


# --- the request Claude gets ----------------------------------------------------------


def test_fetch_then_answer_renders_from_evidence(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(STOCK_CALL), ANSWER])
    result = h.ask("machines in stock?")

    assert result.outcome == "answered"
    assert result.tools_called == ["core_equipment_stock"] and result.tools_ok == ["core_equipment_stock"]
    assert "*Quick Shots*\\n3" in _text(result)
    note = h.result(1)
    assert note["tool_use_id"] == "toolu_1" and not note.get("is_error")
    assert note["content"].startswith("[core_equipment_stock#1]") and '"QUICKSHOT"' in note["content"]


def test_on_step_hears_the_group_being_read_then_the_writing_step(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(STOCK_CALL), ANSWER])
    steps: list[tuple[str, ...]] = []
    result = h.agent.answer("machines in stock?", OPEN, [], steps.append)
    assert result.outcome == "answered"
    assert steps == [("Equipment",), ()]


def test_a_failing_on_step_does_not_stop_the_answer(tmp_path: Path) -> None:
    def boom(groups: tuple[str, ...]) -> None:
        raise RuntimeError("slack is down")

    h = Harness(tmp_path, [msg(STOCK_CALL), ANSWER])
    assert h.agent.answer("machines in stock?", OPEN, [], boom).outcome == "answered"


def test_first_request_offers_endpoint_tools_and_the_map(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(submit(headline="Hello"))])
    h.ask("hi")
    request = h.claude.requests[0]
    names = [t["name"] for t in request["tools"]]
    assert {"core_studhub_parts", "core_equipment_stock", "submit_answer", "report_gap"} <= set(names)
    assert "fetch_more" not in names and "set_sign" not in names
    assert names[-2:] == ["submit_answer", "report_gap"]
    assert request["model"] == "claude-sonnet-5-5" and request["thinking"]["type"] == "adaptive"
    assert request["output_config"] == {"effort": "medium"}
    assert "tool_choice" not in request and not any("strict" in t for t in request["tools"])
    assert [block["text"] for block in request["system"]][1] == "THE MAP"
    assert "cache_control" in request["system"][-1] and "cache_control" not in request["system"][0]
    assert request["messages"][0]["content"].endswith("Question: hi")
    stock = next(t for t in request["tools"] if t["name"] == "core_studhub_inventory")
    assert "partId" in stock["input_schema"]["properties"]
    assert "Exact part id" in stock["input_schema"]["properties"]["partId"]["description"]


def test_non_sales_asker_is_not_offered_sales_tools(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(submit()), msg(submit())])
    h.ask("sales today?", OPEN)
    h.ask("sales today?", SALES)
    open_names = {t["name"] for t in h.claude.requests[0]["tools"]}
    sales_names = {t["name"] for t in h.claude.requests[1]["tools"]}
    assert "v2_sales_summary" not in open_names and "v2_sales_summary" in sales_names
    assert "v2_sales_summary" not in json.dumps(h.claude.requests[0]["tools"])


def test_no_data_question_answers_in_one_round(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(submit(headline="Hello"))])
    result = h.ask("hi")
    assert h.data.requests == [] and result.text.startswith("Hello") and len(h.claude.requests) == 1


def test_a_text_reply_without_tools_is_the_answer(tmp_path: Path) -> None:
    h = Harness(tmp_path, [text_message("I can only read records.")])
    result = h.ask("delete lot 5")
    assert result.outcome == "answered" and "only read records" in result.text


# --- calls in one reply, and a second step ----------------------------------------------


def test_two_calls_in_one_reply_run_and_return_in_one_message(tmp_path: Path) -> None:
    both = msg(call("toolu_a", "core_equipment_builds"), call("toolu_b", "core_equipment_stock"))
    h = Harness(tmp_path, [both, msg(submit())])
    result = h.ask("stock and builds?")
    assert sorted(h.paths()) == ["/api/v1/equipment/builds", "/api/v1/equipment/stock"]
    results = h.results(1)
    assert [r["tool_use_id"] for r in results] == ["toolu_a", "toolu_b"]
    assert results[0]["content"].startswith("[core_equipment_builds#1]")
    assert results[1]["content"].startswith("[core_equipment_stock#1]")
    assert all(r["type"] == "tool_result" for r in results)
    assert result.tools_called == ["core_equipment_builds", "core_equipment_stock"]


def test_second_round_can_use_the_first_rounds_result(tmp_path: Path) -> None:
    replies = [
        msg(call("toolu_1", "core_studhub_parts", q="6-32 X 7/8")),
        msg(call("toolu_2", "core_studhub_inventory", partId="2-CDS200007")),
        msg(submit()),
    ]
    h = Harness(tmp_path, replies)
    h.data.routes["/api/v1/studhub/parts"] = {"data": [{"partId": "2-CDS200007", "description": "6-32 X 7/8"}]}
    h.data.routes["/api/v1/studhub/inventory"] = {"data": [{"partId": "2-CDS200007", "qtyOnHand": 4000}], "meta": {}}
    result = h.ask("how many 6-32 X 7/8 do we have")
    assert result.outcome == "answered"
    assert h.data.requests[0].url.params.get("q") == "6-32 X 7/8"
    assert h.data.requests[1].url.params.get("partId") == "2-CDS200007"
    assert "2-CDS200007" in h.result(1)["content"] and "4000" in h.result(2)["content"]
    assert result.dev_info["rounds"] == 3 and result.dev_info["endpoint_calls"] == 2


def test_requests_are_append_only_and_the_reply_goes_back_whole(tmp_path: Path) -> None:
    thinking = {"type": "thinking", "thinking": "", "signature": "sig-abc"}
    h = Harness(tmp_path, [msg(thinking, STOCK_CALL), msg(call("toolu_2", "core_equipment_builds")), msg(submit())])
    h.ask("stock and builds?")
    for earlier, later in itertools.pairwise(h.claude.requests):
        assert later["messages"][: len(earlier["messages"])] == earlier["messages"]
    assert len({json.dumps(r["system"]) for r in h.claude.requests}) == 1
    assert len({json.dumps(r["tools"]) for r in h.claude.requests}) == 1
    echoed = h.claude.requests[1]["messages"][1]["content"]
    assert echoed[0].type == "thinking" and echoed[0].signature == "sig-abc" and echoed[1].type == "tool_use"


# --- Review focus 1: an answer beside a fetch ---------------------------------------------


def test_submit_beside_a_fetch_is_sent_back(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(STOCK_CALL, submit("toolu_s", headline="Guessing")), ANSWER])
    result = h.ask("machines in stock?")
    first, second = h.results(1)
    assert first["tool_use_id"] == "toolu_1" and first["content"].startswith("[core_equipment_stock#1]")
    assert second["tool_use_id"] == "toolu_s" and second["is_error"] is True
    assert second["content"] == agent_loop.SUBMIT_AFTER_READING
    assert "Guessing" not in result.text and "*Quick Shots*\\n3" in _text(result)


# --- Review focus 2: the last round ---------------------------------------------------------


def test_the_round_before_last_is_told_to_answer(tmp_path: Path) -> None:
    replies = [msg(STOCK_CALL), msg(call("toolu_2", "core_equipment_builds")), ANSWER]
    h = Harness(tmp_path, replies, claude_max_rounds=3)
    result = h.ask("stock then builds")
    assert all(block["type"] == "tool_result" for block in h.results(1))
    closing = h.results(2)
    assert closing[0]["type"] == "tool_result" and closing[-1] == {"type": "text", "text": agent_loop.LAST_ROUND}
    assert result.outcome == "answered"


def test_a_fetch_on_the_last_round_is_never_sent(tmp_path: Path) -> None:
    replies = [msg(STOCK_CALL), msg(gap()), msg(call("toolu_3", "core_equipment_builds"))]
    h = Harness(tmp_path, replies, claude_max_rounds=3)
    result = h.ask("stock then builds")
    assert h.paths() == ["/api/v1/equipment/stock"]
    assert result.outcome == "error" and "too long" in result.text
    assert result.dev_info["calls"][-1]["status"] == "limit"


def test_round_cap_ends_the_question(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(gap()), msg(gap()), msg(gap())], claude_max_rounds=2)
    result = h.ask("loop")
    assert len(h.claude.requests) == 2
    assert result.outcome == "error" and "too long" in result.text


def test_an_invented_number_on_the_last_round_goes_out_labelled(tmp_path: Path) -> None:
    bad = submit(headline="You are on track for the quota of $39,800")
    h = Harness(tmp_path, [msg(gap()), msg(bad)], claude_max_rounds=2)
    result = h.ask("are we on quota?")
    assert UNGROUNDED in result.text and result.outcome != "error"


# --- Review focus 3: one failed call among several -------------------------------------------


def test_one_failed_call_does_not_lose_the_others(tmp_path: Path) -> None:
    three = msg(
        call("toolu_a", "core_equipment_builds"),
        call("toolu_b", "core_equipment_stock"),
        call("toolu_c", "core_equipment_repairs"),
    )
    h = Harness(tmp_path, [three, ANSWER])
    h.data.routes["/api/v1/equipment/builds"] = (500, {"title": "Server Error"})
    h.data.routes["/api/v1/equipment/repairs"] = httpx.ReadTimeout("slow")
    result = h.ask("everything about equipment")
    results = h.results(1)
    assert [r["tool_use_id"] for r in results] == ["toolu_a", "toolu_b", "toolu_c"]
    assert [bool(r.get("is_error")) for r in results] == [True, False, True]
    assert '"status": 500' in results[0]["content"] and '"error": "timeout"' in results[2]["content"]
    assert list(result.evidence) == ["core_equipment_stock#1"]
    assert result.tools_ok == ["core_equipment_stock"]
    assert sorted(result.tools_called) == ["core_equipment_builds", "core_equipment_repairs", "core_equipment_stock"]


def test_a_client_that_raises_is_an_error_result_not_a_crash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(tmp_path, [msg(STOCK_CALL, call("toolu_2", "core_equipment_builds")), msg(submit())])

    real_get = h.agent._core.get

    def flaky(path: str, params: Any = None) -> Any:
        if path.endswith("/stock"):
            raise RuntimeError("boom")
        return real_get(path, params)

    monkeypatch.setattr(h.agent._core, "get", flaky)
    result = h.ask("stock and builds?")
    first, second = h.results(1)
    assert first["is_error"] is True and '"error": "failed"' in first["content"]
    assert second["content"].startswith("[core_equipment_builds#1]")
    assert result.outcome == "answered"


def test_source_down_still_answers(tmp_path: Path) -> None:
    replies = [
        msg(call("toolu_1", "core_heading_planning")),
        msg(submit(headline="Heading data is unavailable", status="no_data")),
    ]
    h = Harness(tmp_path, replies)
    h.data.routes["/api/v1/heading/planning"] = httpx.ConnectError("refused")
    result = h.ask("how's heading?")
    assert '"error": "unavailable"' in h.result(1)["content"] and h.result(1)["is_error"] is True
    assert result.outcome == "no_data" and "Heading data is unavailable" in result.text
    assert result.tools_ok == []


def test_core_400_allowed_list_reaches_the_model(tmp_path: Path) -> None:
    problem = {"title": "Bad Request", "detail": "Unknown query parameter(s): x", "allowed": ["q"]}
    h = Harness(tmp_path, [msg(call("toolu_1", "core_equipment_parts", q="bracket")), msg(submit())])
    h.data.routes["/api/v1/equipment/parts"] = (400, problem)
    h.ask("part number for the bracket?")
    note = h.result(1)
    assert '"allowed": ["q"]' in note["content"] and '"status": 400' in note["content"] and note["is_error"] is True


# --- Review focus 4: tools and values the asker may not use -----------------------------------


def test_guessed_sales_tool_is_refused_without_a_request(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(call("toolu_1", "v2_sales_summary")), msg(submit())])
    result = h.ask("sales today?", OPEN)
    assert h.data.requests == []
    note = h.result(1)
    assert note["is_error"] is True and "not offered" in note["content"]
    assert result.tools_called == [] and result.dev_info["calls"][0]["status"] == "refused"


def test_sales_only_value_is_refused_for_open_asker(tmp_path: Path) -> None:
    items = {"from": "2026-01-01", "to": "2026-10-07", "sort": "amount"}
    h = Harness(tmp_path, [msg(call("toolu_1", "v2_sales_items", **items)), msg(submit())])
    h.ask("top items by revenue?", OPEN)
    assert h.data.requests == []
    assert "sales access" in h.result(1)["content"] and h.result(1)["is_error"] is True

    h2 = Harness(tmp_path, [msg(call("toolu_1", "v2_sales_items", **items)), msg(submit())])
    h2.data.routes["/v2/sales/items"] = {"data": []}
    h2.ask("top items by revenue?", SALES)
    assert [r.url.params.get("sort") for r in h2.data.requests] == ["amount"]


def test_results_pass_the_money_gate_before_the_model_or_a_trace_sees_them(tmp_path: Path) -> None:
    items = {"data": [{"itemId": "2-CDS200007", "quantity": 12, "amount": 98765.43}], "meta": {"rangeAmount": 55555.5}}
    ask = {"from": "2026-01-01", "to": "2026-10-07"}

    h = Harness(tmp_path, [msg(call("toolu_1", "v2_sales_items", sort="quantity", **ask)), msg(submit())])
    h.data.routes["/v2/sales/items"] = items
    result = h.ask("top items?", OPEN)
    sent = json.dumps(h.claude.requests[1]["messages"], default=str)
    assert "2-CDS200007" in sent and "98765" not in sent and "55555" not in sent
    assert "98765" not in json.dumps(result.evidence["v2_sales_items#1"].data)

    h2 = Harness(tmp_path, [msg(call("toolu_1", "v2_sales_items", **ask)), msg(submit())])
    h2.data.routes["/v2/sales/items"] = items
    h2.ask("top items?", SALES)
    assert "98765.43" in json.dumps(h2.claude.requests[1]["messages"], default=str)


def test_an_unknown_tool_name_is_an_error_result(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(call("toolu_1", "fetch_more", need="more")), msg(submit())])
    h.ask("anything")
    assert h.data.requests == [] and "not offered" in h.result(1)["content"]


# --- Review focus 5: repeats ------------------------------------------------------------------


def test_same_call_twice_in_one_reply_fetches_once(tmp_path: Path) -> None:
    twice = msg(call("toolu_a", "core_equipment_stock"), call("toolu_b", "core_equipment_stock"))
    h = Harness(tmp_path, [twice, msg(submit())])
    result = h.ask("stock stock")
    assert len(h.data.requests) == 1 and result.tools_called == ["core_equipment_stock"]
    first, second = h.results(1)
    assert first["content"].startswith("[core_equipment_stock#1]")
    assert (
        "already fetched" in second["content"] and not second.get("is_error") and "QUICKSHOT" not in second["content"]
    )


def test_same_call_in_a_later_round_points_at_the_first(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(STOCK_CALL), msg(call("toolu_2", "core_equipment_stock")), msg(submit())])
    result = h.ask("stock?")
    assert len(h.data.requests) == 1 and result.tools_called == ["core_equipment_stock"]
    note = h.result(2)["content"]
    assert "already fetched" in note and "core_equipment_stock#1" in note and "QUICKSHOT" not in note


# --- parameters ---------------------------------------------------------------------------------


def test_bad_params_are_refused_without_http(tmp_path: Path) -> None:
    bad = msg(call("toolu_a", "core_equipment_serial", bogus=1), call("toolu_b", "core_studhub_lots", perPage="lots"))
    h = Harness(tmp_path, [bad, msg(submit())])
    h.ask("serial?")
    assert h.data.requests == []
    first, second = h.results(1)
    assert "unknown parameter" in first["content"] and "allowed are" in first["content"]
    assert "perPage" in second["content"] and "integer" in second["content"]
    assert first["is_error"] is True and second["is_error"] is True


def test_param_values_take_catalogue_types(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(call("toolu_1", "core_studhub_lots", perPage="50", page=2, q="  ")), msg(submit())])
    h.data.routes["/api/v1/studhub/lots"] = {"data": [], "meta": {"total": 0}}
    h.ask("lots?")
    params = h.data.requests[0].url.params
    assert params.get("perPage") == "50" and params.get("page") == "2"
    assert "q" not in params  # blank values are dropped


def test_an_enum_value_outside_the_list_names_the_list(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(call("toolu_1", "core_studhub_lots", status="OPEN")), msg(submit())])
    h.ask("open lots?")
    assert h.data.requests == []
    assert "PENDING" in h.result(1)["content"] and "PROCESSING" in h.result(1)["content"]


@pytest.mark.parametrize("value", ["..", ".", " .. "])
def test_a_dots_only_path_value_is_refused_before_any_request(tmp_path: Path, value: str) -> None:
    h = Harness(tmp_path, [msg(call("toolu_1", "core_studhub_lot", lot=value)), msg(submit())])
    h.ask("lot ..?")
    assert h.data.requests == []
    assert h.result(1)["content"].startswith("[error] core_studhub_lot")


# --- limits ---------------------------------------------------------------------------------------


def test_call_limit_refuses_the_call_past_it(tmp_path: Path) -> None:
    three = msg(
        call("toolu_a", "core_equipment_stock"),
        call("toolu_b", "core_equipment_builds"),
        call("toolu_c", "core_equipment_repairs"),
    )
    h = Harness(tmp_path, [three, msg(call("toolu_d", "core_heading_headers")), msg(submit())], claude_max_tool_calls=2)
    result = h.ask("everything")
    assert sorted(h.paths()) == ["/api/v1/equipment/builds", "/api/v1/equipment/stock"]
    third = h.result(1, 2)
    assert third["is_error"] is True and third["content"] == agent_loop.CALL_LIMIT
    assert h.result(2)["content"] == agent_loop.CALL_LIMIT
    assert result.dev_info["endpoint_calls"] == 2


def test_no_new_call_near_the_spend_limit(tmp_path: Path) -> None:
    # One round costs 0.3 cents: past two-thirds of 0.4 cents, under the hard stop.
    h = Harness(tmp_path, [msg(STOCK_CALL), msg(submit())], question_max_dollars=0.004)
    result = h.ask("stock")
    note = h.result(1)
    assert note["is_error"] is True and "close to its time or spend limit" in note["content"]
    assert h.data.requests == [] and result.tools_called == []


def test_the_hard_limit_stops_the_question(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(STOCK_CALL), msg(submit())], question_max_dollars=0.0001)
    result = h.ask("stock")
    assert result.outcome == "error" and "took too long" in result.text
    assert len(h.claude.requests) == 1


def test_cache_marks_stop_at_three(tmp_path: Path) -> None:
    replies = [
        msg(STOCK_CALL),
        msg(call("toolu_2", "core_equipment_builds")),
        msg(gap("toolu_g")),
        msg(call("toolu_3", "core_equipment_repairs")),
        msg(call("toolu_4", "core_heading_headers")),
        msg(submit()),
    ]
    h = Harness(tmp_path, replies, claude_max_rounds=7)
    h.ask("follow the trail")
    final = h.claude.requests[-1]["messages"]
    marked = [
        i
        for i, m in enumerate(final)
        if m["role"] == "user" and isinstance(m["content"], list) and any("cache_control" in b for b in m["content"])
    ]
    assert marked == [2, 4, 8]  # three rounds that fetched; the gap round and the fourth fetch are not marked
    assert isinstance(final[0]["content"], str)


# --- finishing --------------------------------------------------------------------------------------


def test_invented_number_bounced_once_then_labelled(tmp_path: Path) -> None:
    bad = submit(headline="You are on track for the quota of $39,800")
    h = Harness(tmp_path, [msg(bad), msg(bad)])
    result = h.ask("are we on quota?")
    assert len(h.claude.requests) == 2
    bounce = h.result(1)
    assert bounce["is_error"] is True and "$39,800" in bounce["content"]
    assert UNGROUNDED in result.text and result.dev_info["bounces"] == 1


def test_report_gap_sets_no_endpoint_and_logs(tmp_path: Path) -> None:
    missing = call(
        "toolu_gap",
        "report_gap",
        asked="parts below minimum",
        missing="no reorder minimum endpoint",
        would_need="GET /parts/low",
    )
    h = Harness(tmp_path, [msg(missing, submit(headline="Core has no reorder-minimum list yet"))])
    result = h.ask("which parts are below minimum?")
    assert result.outcome == "no_endpoint" and len(h.claude.requests) == 1
    assert h.log_lines()[0]["gaps"][0]["missing"] == "no reorder minimum endpoint"


def test_refusal_reply(tmp_path: Path) -> None:
    h = Harness(tmp_path, [make_message([], stop_reason="refusal")])
    result = h.ask("something odd")
    assert result.outcome == "error" and "can't help with that" in result.text


@pytest.mark.parametrize("stop", ["max_tokens", "model_context_window_exceeded"])
def test_a_cut_off_reply_never_runs_its_tool_calls(tmp_path: Path, stop: str) -> None:
    h = Harness(tmp_path, [msg(STOCK_CALL, stop=stop)])
    result = h.ask("stock")
    assert h.data.requests == [] and result.outcome == "error" and "too long" in result.text


def test_claude_unavailable_is_a_short_reply(tmp_path: Path) -> None:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    error = anthropic.RateLimitError("slow down", response=httpx.Response(429, request=request), body=None)
    h = Harness(tmp_path, [error])
    result = h.ask("hi")
    assert result.outcome == "error" and "busy" in result.text


def test_budget_reached_reply(tmp_path: Path) -> None:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    message = "You have reached your specified workspace API usage limits. You will regain access on 2027-01-01."
    error = anthropic.BadRequestError(message, response=httpx.Response(400, request=request), body=None)
    h = Harness(tmp_path, [error])
    result = h.ask("hi")
    assert result.outcome == "error" and result.text == agent_loop.BUDGET


def test_history_reaches_the_model(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(submit())])
    h.ask("and last year?", history=[("how many quick shots this year?", "40 so far.")])
    content = str(h.claude.requests[0]["messages"][0]["content"])
    assert "how many quick shots this year?" in content and "40 so far." in content and "and last year?" in content


def test_core_results_are_stamped_in_server_local_time_not_utc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import UTC

    fetched = datetime(2026, 10, 7, 18, 5, 0, tzinfo=UTC)
    monkeypatch.setattr("src.connectbot.readonly_http._now", lambda: fetched)
    h = Harness(tmp_path, [msg(STOCK_CALL), msg(submit())])
    result = h.ask("machines in stock?")

    local = fetched.astimezone().isoformat(timespec="seconds")
    assert result.evidence["core_equipment_stock#1"].as_of == local
    assert f"as of {local}" in h.result(1)["content"]


# --- logs ---------------------------------------------------------------------------------------------


def test_no_dollar_value_in_logs_or_question_log(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    summary = {"date": "2026-10-07", "periods": {"day": {"sales": 98765.43, "orders": 9}}}
    kpi = {"source": "v2_sales_summary#1", "field": "periods.day.sales", "label": "Sales", "format": "usd"}
    replies = [
        msg(call("toolu_1", "v2_sales_summary"), call("toolu_2", "v2_sales_customers", search="spent $4,200.00")),
        msg(submit(layout="quick", headline="Sales today", kpis=[kpi])),
    ]
    h = Harness(tmp_path, replies)
    h.data.routes["/v2/sales/summary"] = summary
    h.data.routes["/v2/sales/customers"] = {"data": []}
    result = h.ask("sales today vs the $5,000.00 target?", SALES)
    assert "$98,765" in _text(result)
    assert "98765" not in caplog.text and "98,765" not in caplog.text
    log_text = h.log_path.read_text(encoding="utf-8")
    assert "98765" not in log_text and "$5,000.00" not in log_text and "$4,200.00" not in log_text
    assert log_text.count("$[masked]") == 2


def test_question_log_and_dev_info_carry_spend(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(STOCK_CALL), msg(submit())])
    result = h.ask("stock?")
    spend = result.dev_info["spend"]
    assert spend["calls"] == 2 and spend["input_tokens"] == 2000
    assert spend["dollars"] == pytest.approx(2 * ROUND_DOLLARS, abs=1e-6)
    assert result.dev_info["model"] == "claude-sonnet-5-5" and result.dev_info["effort"] == "medium"
    assert "planner" not in result.dev_info and "depth" not in result.dev_info
    line = h.log_lines()[0]
    assert line["tools"] == ["core_equipment_stock"] and line["outcome"] == "answered"
    assert line["dollars"] == spend["dollars"] and line["calls"] == 2
    assert line["model"] == "claude-sonnet-5-5" and line["rounds"] == 2


def test_question_log_records_requests_with_params_and_status(tmp_path: Path) -> None:
    replies = [
        msg(call("toolu_1", "core_studhub_parts", q="6-32 X 7/8"), call("toolu_2", "core_equipment_serial", bogus=1)),
        msg(call("toolu_3", "core_equipment_builds")),
        msg(submit()),
    ]
    h = Harness(tmp_path, replies)
    h.data.routes["/api/v1/studhub/parts"] = {"data": [{"partId": "2-CDS200007", "description": "SECRET-ROW"}]}
    h.data.routes["/api/v1/equipment/builds"] = (500, {"title": "Server Error"})
    h.ask("how many 6-32 X 7/8?")
    line = h.log_lines()[0]
    assert line["requests"] == [
        {"round": 1, "tool": "core_equipment_serial", "params": {"bogus": 1}, "status": "refused"},
        {"round": 1, "tool": "core_studhub_parts", "params": {"q": "6-32 X 7/8"}, "status": 200},
        {"round": 2, "tool": "core_equipment_builds", "params": {}, "status": 500},
    ]
    assert "SECRET-ROW" not in h.log_path.read_text(encoding="utf-8")


def test_dev_info_and_log_split_the_time_by_step(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(STOCK_CALL), msg(submit())])
    result = h.ask("stock?")
    assert set(result.dev_info["timings"]) == {"model", "fetch"}
    assert all(seconds >= 0 for seconds in result.dev_info["timings"].values())
    assert {"model_s", "fetch_s"} <= set(h.log_lines()[0])


# --- Final review fixes ---------------------------------------------------------------------


def test_a_gap_listed_after_the_answer_still_sets_the_outcome(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(submit(headline="No such list yet"), gap())])
    result = h.ask("which parts are below minimum?")
    assert result.outcome == "no_endpoint" and h.log_lines()[0]["outcome"] == "no_endpoint"


def test_an_answer_beside_a_refused_fetch_on_the_last_round_is_kept(tmp_path: Path) -> None:
    replies = [
        msg(STOCK_CALL),
        msg(call("toolu_2", "core_equipment_builds"), submit("toolu_s", layout="quick", kpis=[KPI])),
    ]
    h = Harness(tmp_path, replies, claude_max_rounds=2)
    result = h.ask("stock then builds")
    assert h.paths() == ["/api/v1/equipment/stock"]
    assert result.outcome == "answered" and "*Quick Shots*\\n3" in _text(result)


def test_an_answer_beside_a_repeat_call_is_kept(tmp_path: Path) -> None:
    h = Harness(tmp_path, [msg(STOCK_CALL), msg(call("toolu_2", "core_equipment_stock"), submit(kpis=[KPI]))])
    result = h.ask("machines in stock?")
    assert len(h.claude.requests) == 2 and result.outcome == "answered"


def test_open_asker_must_name_a_sales_only_parameter(tmp_path: Path) -> None:
    # Upstream sorts by dollars when `sort` is left out; the gate hides the amounts but not the order.
    items = {"from": "2026-01-01", "to": "2026-10-07"}
    h = Harness(tmp_path, [msg(call("toolu_1", "v2_sales_items", **items)), msg(submit())])
    h.ask("what sold the most?", OPEN)
    assert h.data.requests == []
    assert h.result(1)["is_error"] is True and "'sort'" in h.result(1)["content"]

    h2 = Harness(tmp_path, [msg(call("toolu_1", "v2_sales_items", **items)), msg(submit())])
    h2.data.routes["/v2/sales/items"] = {"data": []}
    h2.ask("what sold the most?", SALES)
    assert len(h2.data.requests) == 1


def _clock_after_first_reply(h: Harness, monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    """The question starts at 0 s; once Claude has replied once, `seconds` have passed."""
    fake = SimpleNamespace(monotonic=lambda: seconds if h.claude.requests else 0.0)
    monkeypatch.setattr(agent_loop, "time", fake)


def test_no_new_call_near_the_time_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(tmp_path, [msg(STOCK_CALL), msg(submit())], claude_deadline_seconds=30)
    _clock_after_first_reply(h, monkeypatch, 21.0)
    result = h.ask("stock")
    assert h.data.requests == [] and result.outcome == "answered"
    assert "close to its time or spend limit" in h.result(1)["content"]


def test_the_time_limit_stops_the_question(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(tmp_path, [msg(gap()), msg(submit())], claude_deadline_seconds=30)
    _clock_after_first_reply(h, monkeypatch, 31.0)
    result = h.ask("stock")
    assert result.outcome == "error" and "took too long" in result.text and len(h.claude.requests) == 1


def test_each_claude_request_may_only_take_the_time_left(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(tmp_path, [msg(gap()), msg(submit())], claude_deadline_seconds=30)
    _clock_after_first_reply(h, monkeypatch, 12.0)
    h.ask("stock")
    assert [r["timeout"] for r in h.claude.requests] == [30.0, 18.0]
