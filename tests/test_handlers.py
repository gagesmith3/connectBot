"""Slack wiring: who is asking, where, follow-up history, and the [DEV] traces."""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from slack_sdk.models.blocks import SectionBlock

from src.connectbot.agent_loop import AgentResult
from src.connectbot.history import History
from tests.conftest import FakeClaude, FakeDataServer, make_message, make_settings

NOW = datetime(2026, 10, 7, 14, 5)


class FakeApp:
    def __init__(self) -> None:
        self.handlers: dict[str, Callable[..., Any]] = {}

    def event(self, name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def register(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.handlers[name] = fn
            return fn

        return register


class FakeSlack:
    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []
        self.updates: list[dict[str, Any]] = []

    def chat_postMessage(self, **kwargs: Any) -> dict[str, Any]:
        self.posts.append(kwargs)
        return {"ok": True, "ts": f"100.{len(self.posts)}"}

    def chat_update(self, **kwargs: Any) -> dict[str, Any]:
        self.updates.append(kwargs)
        return {"ok": True}

    def final_text(self) -> str:
        sent = [u for u in self.updates if u.get("text") not in (".", "..", "...")] or self.posts
        return sent[-1]["text"]


class StubAgent:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any, list[tuple[str, str]]]] = []

    def answer(self, question: str, audience: Any, history: Any) -> AgentResult:
        self.calls.append((question, audience, list(history)))
        return AgentResult(text=f"answer to {question}", blocks=[SectionBlock(text="ok")], outcome="answered")


class _Log:
    def info(self, *args: Any, **kwargs: Any) -> None: ...
    def error(self, *args: Any, **kwargs: Any) -> None: ...
    def warning(self, *args: Any, **kwargs: Any) -> None: ...


def _wire(agent: Any, sales_users: set[str] | None = None) -> tuple[FakeApp, History]:
    from src.connectbot.handlers import setup_handlers

    app = FakeApp()
    history = History()
    settings = make_settings(sales_access_users=sales_users or {"U_SALES"})
    setup_handlers(app, settings, agent=agent, history=history)  # type: ignore[arg-type]
    return app, history


def _mention(app: FakeApp, slack: FakeSlack, user: str, text: str, thread_ts: str | None = None) -> None:
    event = {"type": "app_mention", "channel": "C1", "user": user, "text": f"<@UBOT> {text}", "ts": "1.1"}
    if thread_ts:
        event["thread_ts"] = thread_ts
    app.handlers["app_mention"](body={"event": event}, client=slack, say=lambda **_: None, logger=_Log())


def _dm(app: FakeApp, slack: FakeSlack, user: str, text: str, channel_type: str = "im") -> None:
    event = {"type": "message", "channel": "D1", "channel_type": channel_type, "user": user, "text": text, "ts": "2.2"}
    app.handlers["message"](event=event, client=slack, say=lambda **_: None, logger=_Log())


def test_dm_and_channel_audiences() -> None:
    agent = StubAgent()
    app, _ = _wire(agent)
    _dm(app, FakeSlack(), "U_SALES", "sales today?")
    _mention(app, FakeSlack(), "U_SALES", "sales today?")
    _dm(app, FakeSlack(), "U_SALES", "sales today?", channel_type="mpim")
    _dm(app, FakeSlack(), "U_OTHER", "sales today?")

    audiences = [call[1] for call in agent.calls]
    assert [(a.is_dm, a.sales) for a in audiences] == [(True, True), (False, False), (False, False), (True, False)]
    assert agent.calls[0][0] == "sales today?"  # mention prefix and whitespace stripped
    assert agent.calls[1][0] == "sales today?"


def test_history_is_per_user() -> None:
    agent = StubAgent()
    app, _ = _wire(agent)
    _mention(app, FakeSlack(), "U_A", "heading today?", thread_ts="9.9")
    _mention(app, FakeSlack(), "U_B", "and wire?", thread_ts="9.9")
    _mention(app, FakeSlack(), "U_A", "and yesterday?", thread_ts="9.9")

    assert agent.calls[1][2] == []
    assert agent.calls[2][2] == [("heading today?", "answer to heading today?")]


def test_reply_replaces_the_loading_message() -> None:
    app, _ = _wire(StubAgent())
    slack = FakeSlack()
    _dm(app, slack, "U_A", "heading today?")
    assert slack.posts[0]["text"] == "..."
    assert slack.final_text() == "answer to heading today?"


def test_help_is_answered_from_the_catalogue_without_claude() -> None:
    agent = StubAgent()
    app, _ = _wire(agent)
    slack = FakeSlack()
    _dm(app, slack, "U_A", "help")
    assert agent.calls == []
    text = json.dumps([p.get("blocks") for p in slack.posts], default=lambda b: b.to_dict())
    assert "Equipment" in text and "Heading" in text


def test_agent_crash_gives_a_plain_error_without_details() -> None:
    class Boom:
        def answer(self, *args: Any) -> AgentResult:
            raise RuntimeError("secret-internal-detail")

    app, _ = _wire(Boom())
    slack = FakeSlack()
    _dm(app, slack, "U_A", "heading today?")
    assert "secret-internal-detail" not in slack.final_text()


def _quote_agent(tmp_path: Path) -> Any:
    from src.connectbot.handlers import build_agent

    quote = {
        "quoteId": "Q-1",
        "customer": "Acme",
        "lines": [{"part": "P1", "quantity": 10, "costTotal": 111.11, "materialCost": 77.77, "sellTotal": 999.99}],
    }
    data = FakeDataServer({"/api/v1/orders/quotes/Q-1": quote})
    claude = FakeClaude(
        [
            make_message(
                [
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "core_orders_quote",
                        "input": {"id": "Q-1"},
                        "caller": {"type": "direct"},
                    }
                ],
                stop_reason="tool_use",
            ),
            make_message(
                [
                    {
                        "type": "tool_use",
                        "id": "toolu_2",
                        "name": "submit_answer",
                        "input": {
                            "layout": "prose",
                            "headline": "Quote Q-1",
                            "body": "10 of P1.",
                            "status": "answered",
                        },
                        "caller": {"type": "direct"},
                    }
                ],
                stop_reason="tool_use",
            ),
        ]
    )
    settings = make_settings(sales_access_users={"U_SALES"}, question_log_file=str(tmp_path / "q.jsonl"))
    return build_agent(settings, sdk=claude, core=data.core(), v2=data.v2(), clock=lambda: NOW)


def test_dev_trace_has_no_hidden_fields(tmp_path: Path) -> None:
    app, _ = _wire(_quote_agent(tmp_path))
    slack = FakeSlack()
    _dm(app, slack, "U_SALES", "[DEV FULL] what is on quote Q-1?")

    everything = json.dumps(slack.posts + slack.updates, default=lambda b: b.to_dict())
    assert "core_orders_quote" in everything and "core_orders_quote#1" in everything  # trace present
    assert "999.99" in everything  # sales user in a DM sees the sell side in FULL mode
    for hidden in ("costTotal", "111.11", "materialCost", "77.77"):
        assert hidden not in everything, hidden


def test_no_old_brain_modules_remain() -> None:
    for name in (
        "orchestrator",
        "tool_router",
        "keyword_router",
        "intent_parser",
        "openrouter_client",
        "ollama_client",
        "llm_client",
        "insights",
        "api_client",
    ):
        assert importlib.util.find_spec(f"src.connectbot.{name}") is None, name


def test_no_openrouter_in_runtime_config() -> None:
    settings = vars(make_settings())
    for gone in ("openrouter", "ollama", "llm_provider", "tool_router", "agent_mode", "social", "answer_spec_enabled"):
        assert not any(gone in key for key in settings), gone
    source = (Path(__file__).resolve().parents[1] / "src" / "connectbot" / "config.py").read_text(encoding="utf-8")
    assert "OPENROUTER" not in source and "OLLAMA" not in source


def test_build_agent_uses_one_client_with_the_configured_model_and_effort() -> None:
    from src.connectbot.handlers import build_agent

    data = FakeDataServer()
    agent = build_agent(make_settings(claude_effort="low"), sdk=FakeClaude(), core=data.core(), v2=data.v2())
    assert agent._claude.model == "claude-sonnet-5-5" and agent._claude.effort == "low"
    assert not hasattr(agent, "_planner") and not hasattr(agent, "_fast")
    assert "## Areas" in agent._system[1]["text"]  # the real map is loaded


def test_final_answer_is_never_overwritten_by_a_late_loading_frame() -> None:
    import threading
    import time

    from src.connectbot.handlers import _finalize, _start_animation

    class SlowSlack(FakeSlack):
        """A loading frame takes 0.3s to reach Slack; `updates` is the order Slack applies them."""

        def __init__(self) -> None:
            super().__init__()
            self.frame_in_flight = threading.Event()

        def chat_update(self, **kwargs: Any) -> dict[str, Any]:
            if kwargs.get("text") in (".", "..", "..."):
                self.frame_in_flight.set()
                time.sleep(0.3)
            return super().chat_update(**kwargs)

    slack = SlowSlack()
    placeholder = {"ts": "100.1"}
    stop = _start_animation(slack, "D1", placeholder, interval=0.01)
    assert slack.frame_in_flight.wait(2)
    _finalize(slack, "D1", placeholder, "the answer", [SectionBlock(text="the answer")], stop)
    time.sleep(0.5)
    assert slack.updates[-1]["text"] == "the answer"


def test_loading_animation_stays_under_slacks_update_rate() -> None:
    import inspect

    from src.connectbot.handlers import _start_animation

    interval = inspect.signature(_start_animation).parameters["interval"].default
    assert 60 / interval <= 45  # chat.update is Tier 3: about 50 a minute


def test_fallback_post_removes_the_stuck_placeholder() -> None:
    from src.connectbot.handlers import _finalize

    class RateLimited(FakeSlack):
        def __init__(self) -> None:
            super().__init__()
            self.deleted: list[dict[str, Any]] = []

        def chat_update(self, **kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("ratelimited")

        def chat_delete(self, **kwargs: Any) -> dict[str, Any]:
            self.deleted.append(kwargs)
            return {"ok": True}

    slack = RateLimited()
    _finalize(slack, "D1", {"ts": "100.1"}, "the answer", [SectionBlock(text="the answer")], None)
    assert slack.posts[-1]["text"] == "the answer"
    assert slack.deleted == [{"channel": "D1", "ts": "100.1"}]
