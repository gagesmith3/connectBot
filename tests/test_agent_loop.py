"""The agent: Haiku plans the calls, code fetches them, Sonnet explains. Fakes only."""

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
from tests.conftest import FakeClaude, FakeDataServer, make_message, make_settings, text_message

ENTRIES = load_catalog()[0]
NOW = datetime(2026, 10, 7, 14, 5)
OPEN = for_user("U_OPEN", True, {"U_SALES"})
SALES = for_user("U_SALES", True, {"U_SALES"})
STOCK = {"data": [{"name": "QUICKSHOT", "spec": "STD", "type": "MACHINE", "units": 3}], "meta": {"total": 1}}
USAGE = {"input_tokens": 1000, "output_tokens": 100, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}


def _calls(*calls: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    return {"calls": [{"tool": t, "params": [{"name": k, "value": str(v)} for k, v in p.items()]} for t, p in calls]}


def plan(*calls: tuple[str, dict[str, Any]]) -> Any:
    return make_message([{"type": "text", "text": json.dumps(_calls(*calls))}], usage=USAGE)


def tool_use(name: str, tool_input: dict[str, Any], use_id: str) -> dict[str, Any]:
    return {"type": "tool_use", "id": use_id, "name": name, "input": tool_input}


def submit(use_id: str = "toolu_submit", **spec: Any) -> dict[str, Any]:
    body = {"layout": "prose", "headline": "Done", "status": "answered"}
    body.update(spec)
    return tool_use("submit_answer", body, use_id)


def more(use_id: str, need: str) -> dict[str, Any]:
    return tool_use("fetch_more", {"need": need}, use_id)


def msg(*blocks: dict[str, Any], stop: str = "tool_use") -> Any:
    return make_message(list(blocks), stop_reason=stop, usage=USAGE)


class Harness:
    def __init__(self, tmp_path: Path, replies: list[Any], fast: bool = False, **settings: Any) -> None:
        self.claude = FakeClaude(replies)
        self.data = FakeDataServer()
        self.log_path = tmp_path / "questions.jsonl"
        self.agent = Agent(
            planner=ClaudeClient(self.claude, model="claude-haiku-5-5", effort="low", thinking=False, max_tokens=2000),
            claude=ClaudeClient(self.claude, model="claude-sonnet-5-5", effort="low"),
            fast=ClaudeClient(self.claude, model="claude-haiku-5-5", effort="low", thinking=False) if fast else None,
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

    def explain_prompt(self, index: int = 1) -> str:
        return str(self.claude.requests[index]["messages"][0]["content"])

    def last_results(self, request_index: int) -> list[dict[str, Any]]:
        return list(self.claude.requests[request_index]["messages"][-1]["content"])

    def log_lines(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines()]


def _text(result: AgentResult) -> str:
    return json.dumps([b.to_dict() for b in result.blocks], ensure_ascii=False) + result.text


KPI = {"source": "core_equipment_stock#1", "field": "data.0.units", "label": "Quick Shots", "format": "int"}


def test_plan_fetch_explain_renders_from_evidence(tmp_path: Path) -> None:
    replies = [plan(("core_equipment_stock", {})), msg(submit(layout="quick", headline="In stock", kpis=[KPI]))]
    h = Harness(tmp_path, replies)
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    result = h.ask("machines in stock?")

    assert result.outcome == "answered" and result.tools_called == ["core_equipment_stock"]
    assert "*Quick Shots*\\n3" in _text(result)
    planner, explainer = h.claude.requests
    assert planner["model"] == "claude-haiku-5-5" and planner["thinking"] == {"type": "disabled"}
    assert planner["output_config"]["format"]["type"] == "json_schema" and "tools" not in planner
    assert "core_equipment_stock(" in planner["system"][0]["text"]
    assert explainer["model"] == "claude-sonnet-5-5"
    assert "core_equipment_stock(" not in json.dumps(explainer["system"]) + json.dumps(explainer["tools"])
    assert {t["name"] for t in explainer["tools"]} == {"submit_answer", "report_gap", "fetch_more"}
    prompt = h.explain_prompt()
    assert "[core_equipment_stock#1]" in prompt and '"QUICKSHOT"' in prompt and "machines in stock?" in prompt


def test_several_planned_calls_all_fetch_and_extra_calls_are_dropped(tmp_path: Path) -> None:
    calls = [("core_studhub_lots", {"perPage": n}) for n in range(1, 9)]
    h = Harness(tmp_path, [plan(*calls), msg(submit())])
    h.data.routes["/api/v1/studhub/lots"] = {"data": [], "meta": {"total": 0}}
    result = h.ask("lots eight ways")
    assert len(h.data.requests) == 6 and len(result.tools_called) == 6
    assert "core_studhub_lots#6" in h.explain_prompt() and "core_studhub_lots#7" not in h.explain_prompt()


def test_the_same_call_twice_in_one_plan_runs_once(tmp_path: Path) -> None:
    h = Harness(tmp_path, [plan(*[("core_equipment_stock", {})] * 3), msg(submit())])
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    result = h.ask("stock stock stock")
    assert len(h.data.requests) == 1 and result.tools_called == ["core_equipment_stock"]


def test_planned_unoffered_tool_never_runs(tmp_path: Path) -> None:
    h = Harness(tmp_path, [plan(("v2_sales_summary", {})), msg(submit())])
    h.ask("sales today?", OPEN)
    assert h.data.requests == []
    assert "not offered" in h.explain_prompt()
    schema = json.dumps(h.claude.requests[0]["output_config"]["format"]["schema"])
    assert "v2_sales_summary" not in schema and "v2_sales_summary" not in h.claude.requests[0]["system"][0]["text"]


def test_bad_params_are_refused_without_http(tmp_path: Path) -> None:
    replies = [plan(("core_equipment_serial", {"bogus": 1}), ("core_studhub_lots", {"perPage": "lots"})), msg(submit())]
    h = Harness(tmp_path, replies)
    h.ask("serial?")
    assert h.data.requests == []
    prompt = h.explain_prompt()
    assert "unknown parameter" in prompt and "perPage" in prompt


def test_param_values_take_catalogue_types(tmp_path: Path) -> None:
    h = Harness(tmp_path, [plan(("core_studhub_lots", {"perPage": "50", "q": ""})), msg(submit())])
    h.data.routes["/api/v1/studhub/lots"] = {"data": [], "meta": {"total": 0}}
    h.ask("lots?")
    assert h.data.requests[0].url.params.get("perPage") == "50"
    assert "q" not in h.data.requests[0].url.params  # blank values are dropped


def test_core_400_allowed_list_reaches_the_explainer(tmp_path: Path) -> None:
    problem = {"title": "Bad Request", "detail": "Unknown query parameter(s): x", "allowed": ["q"]}
    h = Harness(tmp_path, [plan(("core_equipment_parts", {"q": "bracket"})), msg(submit())])
    h.data.routes["/api/v1/equipment/parts"] = (400, problem)
    h.ask("part number for the bracket?")
    assert '"allowed": ["q"]' in h.explain_prompt() and '"status": 400' in h.explain_prompt()


def test_source_down_still_answers(tmp_path: Path) -> None:
    replies = [
        plan(("core_heading_planning", {})),
        msg(submit(headline="Heading data is unavailable", status="no_data")),
    ]
    h = Harness(tmp_path, replies)
    h.data.routes["/api/v1/heading/planning"] = httpx.ConnectError("refused")
    result = h.ask("how's heading?")
    assert '"error": "unavailable"' in h.explain_prompt()
    assert result.outcome == "no_data" and "Heading data is unavailable" in result.text


def test_fetch_more_stops_at_the_fetch_limit(tmp_path: Path) -> None:
    replies = [
        plan(("core_equipment_stock", {})),
        msg(more("toolu_m1", "the open builds")),
        plan(("core_equipment_builds", {})),
        msg(more("toolu_m2", "the open repairs")),
        msg(submit()),
    ]
    h = Harness(tmp_path, replies, claude_max_fetches=1)
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    h.data.routes["/api/v1/equipment/builds"] = {"data": [{"ref": "B1"}], "meta": {"total": 1}}
    result = h.ask("stock and builds?")
    assert [r.url.path for r in h.data.requests] == ["/api/v1/equipment/stock", "/api/v1/equipment/builds"]
    assert [r["model"].split("-")[1] for r in h.claude.requests] == ["haiku", "sonnet", "haiku", "sonnet", "sonnet"]
    replan = str(h.claude.requests[2]["messages"][0]["content"])
    assert "stock and builds?" in replan and "Still missing: the open builds" in replan
    assert "- core_equipment_stock {}" in replan
    first = h.last_results(3)[0]
    assert "core_equipment_builds#1" in first["content"] and not first.get("is_error")
    second = h.last_results(4)[0]
    assert second["is_error"] is True and "no more" in second["content"]
    assert result.tools_called == ["core_equipment_stock", "core_equipment_builds"]


def test_explainer_requests_are_append_only(tmp_path: Path) -> None:
    replies = [
        plan(("core_equipment_stock", {})),
        msg(more("toolu_m", "the open builds")),
        plan(("core_equipment_builds", {})),
        msg(submit()),
    ]
    h = Harness(tmp_path, replies)
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    h.data.routes["/api/v1/equipment/builds"] = {"data": [], "meta": {"total": 0}}
    h.ask("stock and builds?")
    explain = [r for r in h.claude.requests if r["model"] == "claude-sonnet-5-5"]
    assert len(explain) == 2
    for earlier, later in itertools.pairwise(explain):
        assert later["messages"][: len(earlier["messages"])] == earlier["messages"]
    assert len({json.dumps(r["system"]) for r in explain}) == 1
    assert len({json.dumps(r["tools"]) for r in explain}) == 1


def test_invented_number_bounced_once_then_labelled(tmp_path: Path) -> None:
    bad = submit(headline="You are on track for the quota of $39,800")
    h = Harness(tmp_path, [plan(), msg(bad), msg(bad)])
    result = h.ask("are we on quota?")
    assert len(h.claude.requests) == 3
    bounce = h.last_results(2)[0]
    assert bounce["is_error"] is True and "$39,800" in bounce["content"]
    assert UNGROUNDED in result.text


def test_report_gap_sets_no_endpoint_and_logs(tmp_path: Path) -> None:
    gap = tool_use(
        "report_gap",
        {"asked": "parts below minimum", "missing": "no reorder minimum endpoint", "would_need": "GET /parts/low"},
        "toolu_gap",
    )
    h = Harness(tmp_path, [plan(), msg(gap, submit(headline="Core has no reorder-minimum list yet"))])
    result = h.ask("which parts are below minimum?")
    assert result.outcome == "no_endpoint"
    assert h.log_lines()[0]["gaps"][0]["missing"] == "no reorder minimum endpoint"


def test_unreadable_plan_means_no_calls(tmp_path: Path) -> None:
    h = Harness(tmp_path, [text_message("not json at all"), msg(submit(headline="Hello"))])
    result = h.ask("hi")
    assert h.data.requests == [] and result.text.startswith("Hello")
    assert "No data was fetched" in h.explain_prompt()


def test_refusal_reply(tmp_path: Path) -> None:
    h = Harness(tmp_path, [plan(), make_message([], stop_reason="refusal")])
    result = h.ask("something odd")
    assert result.outcome == "error" and "can't help with that" in result.text


def test_round_cap_ends_the_question(tmp_path: Path) -> None:
    gap = tool_use("report_gap", {"asked": "a", "missing": "b", "would_need": "c"}, "toolu_g")
    h = Harness(tmp_path, [plan(), msg(gap), msg(gap), msg(gap)], claude_max_rounds=2)
    result = h.ask("loop")
    assert len(h.claude.requests) == 3  # planner + 2 explainer rounds
    assert result.outcome == "error" and "too long" in result.text


def test_claude_unavailable_is_a_short_reply(tmp_path: Path) -> None:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    error = anthropic.RateLimitError("slow down", response=httpx.Response(429, request=request), body=None)
    h = Harness(tmp_path, [error])
    result = h.ask("hi")
    assert result.outcome == "error" and "busy" in result.text


def test_history_reaches_both_calls(tmp_path: Path) -> None:
    h = Harness(tmp_path, [plan(), msg(submit())])
    h.ask("and last year?", history=[("how many quick shots this year?", "40 so far.")])
    for request in h.claude.requests:
        content = str(request["messages"][0]["content"])
        assert "how many quick shots this year?" in content and "40 so far." in content
        assert "and last year?" in content


def test_no_dollar_value_in_logs_or_question_log(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    summary = {"date": "2026-10-07", "periods": {"day": {"sales": 98765.43, "orders": 9}}}
    kpi = {"source": "v2_sales_summary#1", "field": "periods.day.sales", "label": "Sales", "format": "usd"}
    replies = [plan(("v2_sales_summary", {})), msg(submit(layout="quick", headline="Sales today", kpis=[kpi]))]
    h = Harness(tmp_path, replies)
    h.data.routes["/v2/sales/summary"] = summary
    result = h.ask("sales today vs the $5,000.00 target?", SALES)
    assert "$98,765" in _text(result)
    assert "98765" not in caplog.text and "98,765" not in caplog.text
    log_text = h.log_path.read_text(encoding="utf-8")
    assert "98765" not in log_text and "$5,000.00" not in log_text and "$[masked]" in log_text


def test_question_log_and_dev_info_carry_spend(tmp_path: Path) -> None:
    h = Harness(tmp_path, [plan(("core_equipment_stock", {})), msg(submit())])
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    result = h.ask("stock?")
    spend = result.dev_info["spend"]
    assert spend["calls"] == 2 and spend["input_tokens"] == 2000
    # Haiku 1000 in / 100 out, then Sonnet 1000 in / 100 out
    expected = (1000 * 0.10 + 100 * 0.50 + 1000 * 2.0 + 100 * 10.0) / 1_000_000
    assert spend["dollars"] == pytest.approx(expected, abs=1e-5)
    line = h.log_lines()[0]
    assert line["tools"] == ["core_equipment_stock"] and line["outcome"] == "answered"
    assert line["dollars"] == spend["dollars"] and line["calls"] == 2


def test_a_call_already_fetched_is_not_fetched_again(tmp_path: Path) -> None:
    stock = ("core_equipment_stock", {})
    h = Harness(tmp_path, [plan(stock), msg(more("toolu_m", "the stock again")), plan(stock), msg(submit())])
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    result = h.ask("stock?")
    assert len(h.data.requests) == 1 and result.tools_called == ["core_equipment_stock"]
    note = h.last_results(3)[0]["content"]
    assert "already fetched" in note and "core_equipment_stock#1" in note and "QUICKSHOT" not in note


def test_dev_info_and_log_split_the_time_by_step(tmp_path: Path) -> None:
    h = Harness(tmp_path, [plan(("core_equipment_stock", {})), msg(submit())])
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    result = h.ask("stock?")
    assert set(result.dev_info["timings"]) == {"plan", "fetch", "explain"}
    assert all(seconds >= 0 for seconds in result.dev_info["timings"].values())
    line = h.log_lines()[0]
    assert {"plan_s", "fetch_s", "explain_s"} <= set(line)


# --- the fast explainer (plan revision R2) --------------------------------------


def plan_as(depth: str, *calls: tuple[str, dict[str, Any]]) -> Any:
    return make_message([{"type": "text", "text": json.dumps({**_calls(*calls), "depth": depth})}], usage=USAGE)


def test_a_simple_question_is_explained_by_the_fast_model(tmp_path: Path) -> None:
    answer = msg(submit(layout="quick", headline="In stock", kpis=[KPI]))
    h = Harness(tmp_path, [plan_as("simple", ("core_equipment_stock", {})), answer], fast=True)
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    result = h.ask("machines in stock?")

    explainer = h.claude.requests[1]
    assert explainer["model"] == "claude-haiku-5-5" and explainer["thinking"] == {"type": "disabled"}
    assert "fallbacks" not in explainer and "betas" not in explainer
    assert {t["name"] for t in explainer["tools"]} == {"submit_answer", "report_gap", "fetch_more"}
    assert "*Quick Shots*\\n3" in _text(result)
    assert result.dev_info["model"] == "claude-haiku-5-5" and result.dev_info["depth"] == "simple"
    assert result.dev_info["spend"]["dollars"] == pytest.approx(0.0003)
    assert h.log_lines()[0]["explainer"] == "claude-haiku-5-5"


@pytest.mark.parametrize("depth", ["full", "nonsense", None])
def test_anything_not_marked_simple_goes_to_the_careful_model(tmp_path: Path, depth: str | None) -> None:
    calls = ("core_equipment_stock", {})
    first = plan(calls) if depth is None else plan_as(depth, calls)
    h = Harness(tmp_path, [first, msg(submit())], fast=True)
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    result = h.ask("compare stock with last month")

    assert h.claude.requests[1]["model"] == "claude-sonnet-5-5"
    assert h.claude.requests[1]["thinking"]["type"] == "adaptive"
    assert result.dev_info["model"] == "claude-sonnet-5-5" and result.dev_info["depth"] == "full"
    assert h.log_lines()[0]["explainer"] == "claude-sonnet-5-5"


def test_a_second_round_after_the_fast_model_goes_to_the_careful_model(tmp_path: Path) -> None:
    invented = msg(submit("toolu_1", headline="You are on track for the quota of $39,800"))
    good = msg(submit("toolu_2", layout="quick", headline="In stock", kpis=[KPI]))
    h = Harness(tmp_path, [plan_as("simple", ("core_equipment_stock", {})), invented, good], fast=True)
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    result = h.ask("machines in stock?")

    assert [r["model"] for r in h.claude.requests] == ["claude-haiku-5-5", "claude-haiku-5-5", "claude-sonnet-5-5"]
    assert h.claude.requests[2]["thinking"]["type"] == "adaptive"
    assert result.dev_info["model"] == "claude-sonnet-5-5" and result.dev_info["bounces"] == 1
    assert result.dev_info["spend"]["dollars"] == pytest.approx(0.00015 + 0.00015 + 0.003)
    assert UNGROUNDED not in result.text


def test_an_unreadable_plan_goes_to_the_careful_model(tmp_path: Path) -> None:
    h = Harness(tmp_path, [text_message("not json"), msg(submit())], fast=True)
    h.ask("machines in stock?")
    assert h.claude.requests[1]["model"] == "claude-sonnet-5-5"


def test_without_a_fast_model_a_simple_question_uses_the_careful_model(tmp_path: Path) -> None:
    h = Harness(tmp_path, [plan_as("simple", ("core_equipment_stock", {})), msg(submit())])
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    result = h.ask("machines in stock?")
    assert h.claude.requests[1]["model"] == "claude-sonnet-5-5"
    assert result.dev_info["model"] == "claude-sonnet-5-5"


def test_core_results_are_stamped_in_server_local_time_not_utc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import UTC

    fetched = datetime(2026, 10, 7, 18, 5, 0, tzinfo=UTC)
    monkeypatch.setattr("src.connectbot.readonly_http._now", lambda: fetched)
    h = Harness(tmp_path, [plan(("core_equipment_stock", {})), msg(submit())])
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    result = h.ask("machines in stock?")

    local = fetched.astimezone().isoformat(timespec="seconds")
    assert result.evidence["core_equipment_stock#1"].as_of == local
    assert f"as of {local}" in h.explain_prompt()


# --- review fixes (2026-11-16) ----------------------------------------------------


def test_sorting_sales_by_dollars_needs_sales_access(tmp_path: Path) -> None:
    calls = ("v2_sales_items", {"from": "2026-01-01", "to": "2026-10-07", "sort": "amount"})
    h = Harness(tmp_path, [plan(calls), msg(submit())])
    h.ask("top items by revenue?", OPEN)
    assert h.data.requests == []
    assert "sort" in h.explain_prompt() and "sales access" in h.explain_prompt()

    h2 = Harness(tmp_path, [plan(calls), msg(submit())])
    h2.data.routes["/v2/sales/items"] = {"data": []}
    h2.ask("top items by revenue?", SALES)
    assert [r.url.params.get("sort") for r in h2.data.requests] == ["amount"]


@pytest.mark.parametrize("value", ["..", ".", " .. "])
def test_a_dots_only_path_value_is_refused_before_any_request(tmp_path: Path, value: str) -> None:
    h = Harness(tmp_path, [plan(("core_studhub_lot", {"lot": value})), msg(submit())])
    h.ask("lot ..?")
    assert h.data.requests == []
    assert "core_studhub_lot" in h.explain_prompt() and "[error]" in h.explain_prompt()


# --- following a trail (several fetch_more rounds) ----------------------------------------

REPAIRS = {"data": [{"ref": "EREP-242", "customer": "SHILO"}], "meta": {"total": 1}}
BUILDS = {"data": [{"ref": "B1"}], "meta": {"total": 1}}


def _trail_harness(tmp_path: Path, replies: list[Any], **settings: Any) -> Harness:
    h = Harness(tmp_path, replies, **settings)
    h.data.routes["/api/v1/equipment/stock"] = STOCK
    h.data.routes["/api/v1/equipment/builds"] = BUILDS
    h.data.routes["/api/v1/equipment/repairs"] = REPAIRS
    h.data.routes["/api/v1/heading/headers"] = {"data": [{"name": "NATIONAL_3"}], "meta": {"total": 1}}
    return h


def test_three_fetches_follow_a_trail_and_a_fourth_is_refused(tmp_path: Path) -> None:
    replies = [
        plan(("core_equipment_stock", {})),
        msg(more("toolu_m1", "the open builds")),
        plan(("core_equipment_builds", {})),
        msg(more("toolu_m2", "the repairs for build B1")),
        plan(("core_equipment_repairs", {})),
        msg(more("toolu_m3", "the header running it")),
        plan(("core_heading_headers", {})),
        msg(more("toolu_m4", "one more thing")),
        msg(submit()),
    ]
    h = _trail_harness(tmp_path, replies)
    result = h.ask("follow the trail")
    assert result.tools_called == [
        "core_equipment_stock",
        "core_equipment_builds",
        "core_equipment_repairs",
        "core_heading_headers",
    ]
    replan = str(h.claude.requests[4]["messages"][0]["content"])
    assert "Still missing: the repairs for build B1" in replan and "- core_equipment_builds {}" in replan
    refused = h.last_results(8)[0]
    assert refused["is_error"] is True and "no more" in refused["content"]
    line = h.log_lines()[-1]
    assert line["fetches"] == 3
    assert line["trail"] == [
        ["core_equipment_stock"],
        ["core_equipment_builds"],
        ["core_equipment_repairs"],
        ["core_heading_headers"],
    ]


def test_fetch_results_get_cache_markers_on_the_first_two_rounds_only(tmp_path: Path) -> None:
    replies = [
        plan(("core_equipment_stock", {})),
        msg(more("toolu_m1", "builds")),
        plan(("core_equipment_builds", {})),
        msg(more("toolu_m2", "repairs")),
        plan(("core_equipment_repairs", {})),
        msg(more("toolu_m3", "headers")),
        plan(("core_heading_headers", {})),
        msg(submit()),
    ]
    h = _trail_harness(tmp_path, replies)
    h.ask("follow the trail")
    final = [r for r in h.claude.requests if r["model"] == "claude-sonnet-5-5"][-1]["messages"]
    marked = [
        i
        for i, m in enumerate(final)
        if m["role"] == "user" and isinstance(m["content"], list) and any("cache_control" in b for b in m["content"])
    ]
    assert marked == [2, 4]  # the first two fetch_more results; the first message and the third result are not
    assert all("cache_control" not in str(m["content"]) for m in final[:1])


def test_fetch_more_is_refused_near_the_spend_limit(tmp_path: Path) -> None:
    replies = [plan(("core_equipment_stock", {})), msg(more("toolu_m1", "builds")), msg(submit())]
    # plan + one Sonnet round cost ~0.32 cents: past two-thirds of 0.4 cents, under the hard stop
    h = _trail_harness(tmp_path, replies, question_max_dollars=0.004)
    result = h.ask("stock then builds")
    refused = h.last_results(2)[0]
    assert refused["is_error"] is True and "close to its time or spend limit" in refused["content"]
    assert result.tools_called == ["core_equipment_stock"]


def test_the_hard_limit_stops_the_question(tmp_path: Path) -> None:
    replies = [plan(("core_equipment_stock", {})), msg(submit())]
    h = _trail_harness(tmp_path, replies, question_max_dollars=0.0001)
    result = h.ask("stock")
    assert result.outcome == "error" and "took too long" in result.text
