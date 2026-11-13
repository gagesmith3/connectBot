"""Shared test doubles. Nothing here touches the network.

The FastAPI side uses the *real* FastAPIClient over an httpx.MockTransport, so
tests exercise the bot's actual request building; only the server is faked.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from datetime import date
from typing import Any

import httpx
import pytest

from src.connectbot.api_client import FastAPIClient
from src.connectbot.config import BotSettings
from src.connectbot.intent_parser import IntentParser
from src.connectbot.orchestrator import ConnectBotOrchestrator
from src.connectbot.response_formatter import ResponseFormatter

FROZEN_TODAY = date(2026, 10, 7)  # a Wednesday


class FakeChatLLM:
    """Scripted LLM without tool calling (like OllamaClient): the orchestrator
    disables its tool router for it. Each call pops the next scripted reply;
    an Exception reply is raised.
    """

    def __init__(self, replies: list[Any] | None = None, tool_replies: list[Any] | None = None):
        self.replies = list(replies or [])
        self.tool_replies = list(tool_replies or [])
        self.calls: list[list[dict[str, Any]]] = []
        self.tool_calls: list[dict[str, Any]] = []

    def complete(self, messages: list[dict[str, str]]) -> tuple[str, str]:
        self.calls.append(messages)
        if not self.replies:
            raise RuntimeError("FakeLLM.complete called with no scripted reply")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply, "fake-model"


class FakeLLM(FakeChatLLM):
    """Scripted LLM with tool calling (like OpenRouterClient). `tool_replies` are
    message dicts, e.g. {"content": "...", "tool_calls": [...]}.
    """

    def complete_with_tools(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], tool_choice: str | None = None
    ) -> tuple[dict[str, Any], str]:
        self.tool_calls.append(
            {
                "messages": [dict(m) for m in messages],
                "tools": [t["function"]["name"] for t in tools],
                "tool_choice": tool_choice,
            }
        )
        if not self.tool_replies:
            raise RuntimeError("FakeLLM.complete_with_tools called with no scripted reply")
        reply = self.tool_replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply, "fake-tool-model"


class FakeFastAPIServer:
    """Path -> JSON body. A path mapped to None (or missing) answers 503."""

    def __init__(self, routes: dict[str, Any] | None = None):
        self.routes: dict[str, Any] = dict(routes or {})
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = self.routes.get(request.url.path)
        if body is None:
            return httpx.Response(503, json={"detail": "unavailable"})
        return httpx.Response(200, json=body)

    @property
    def paths(self) -> list[str]:
        return [r.url.path for r in self.requests]

    def client(self) -> FastAPIClient:
        # Build the client's httpx.Client on the mock transport from the start:
        # a default httpx.Client loads the OS certificate store (~0.3s each).
        real_client = httpx.Client

        def mock_client(**kwargs: Any) -> httpx.Client:
            return real_client(transport=httpx.MockTransport(self.handler), **kwargs)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(httpx, "Client", mock_client)
            return FastAPIClient("http://fastapi.test", "test-key", max_retries=0, retry_backoff_seconds=0)


def make_settings(**overrides: Any) -> BotSettings:
    values: dict[str, Any] = {"slack_bot_token": "xoxb-test", "slack_signing_secret": "s" * 32}
    values.update(overrides)
    return BotSettings(**values)


@pytest.fixture
def fake_api() -> FakeFastAPIServer:
    return FakeFastAPIServer()


@pytest.fixture
def make_orchestrator(fake_api: FakeFastAPIServer) -> Callable[..., ConnectBotOrchestrator]:
    def _make(llm: FakeChatLLM | None = None, **kwargs: Any) -> ConnectBotOrchestrator:
        llm = llm or FakeLLM()
        api = fake_api.client()
        parser = IntentParser("", [], "", llm_client=llm)
        return ConnectBotOrchestrator(
            llm_client=llm, fastapi_client=api, intent_parser=parser, formatter=ResponseFormatter(), **kwargs
        )

    return _make


@pytest.fixture
def orch(make_orchestrator: Callable[..., ConnectBotOrchestrator]) -> ConnectBotOrchestrator:
    return make_orchestrator()


class _FrozenDate(date):
    @classmethod
    def today(cls) -> date:  # type: ignore[override]
        return FROZEN_TODAY


@pytest.fixture(autouse=True)
def frozen_today(monkeypatch: pytest.MonkeyPatch) -> date:
    """Every test sees 2026-10-07 as today (date parsing and tool-router prompts).

    Patches `date` in every connectbot module that imported it, so the fixture
    survives code moving between modules.
    """
    for name, module in list(sys.modules.items()):
        if name.startswith("src.connectbot") and getattr(module, "date", None) is date:
            monkeypatch.setattr(module, "date", _FrozenDate)
    return FROZEN_TODAY


def tool_call(name: str, arguments: dict[str, Any] | str, call_id: str = "c1") -> dict[str, Any]:
    args = arguments if isinstance(arguments, str) else json.dumps(arguments)
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": args}}


# --- Claude (Anthropic SDK) fake --------------------------------------------


def make_message(content: list[dict[str, Any]], stop_reason: str = "end_turn", **extra: Any) -> Any:
    """A real SDK BetaMessage built from a plain dict, so code under test reads
    the same objects the live API returns."""
    from anthropic.types.beta import BetaMessage

    payload: dict[str, Any] = {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }
    payload.update(extra)
    return BetaMessage.model_validate(payload)


def text_message(text: str) -> Any:
    return make_message([{"type": "text", "text": text}])


class _FakeMessages:
    def __init__(self, owner: FakeClaude) -> None:
        self._owner = owner

    def create(self, **kwargs: Any) -> Any:
        import copy

        self._owner.requests.append(copy.deepcopy(kwargs))
        if not self._owner.replies:
            raise RuntimeError("FakeClaude called with no scripted reply")
        reply = self._owner.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class _FakeBeta:
    def __init__(self, owner: FakeClaude) -> None:
        self.messages = _FakeMessages(owner)


class FakeClaude:
    """Stands in for anthropic.Anthropic(): `.beta.messages.create(**kwargs)`
    records a deep copy of kwargs and returns the next scripted reply."""

    def __init__(self, replies: list[Any] | None = None) -> None:
        self.replies: list[Any] = list(replies or [])
        self.requests: list[dict[str, Any]] = []
        self.beta = _FakeBeta(self)


# --- Core API + FastAPI /v2 fake --------------------------------------------


class FakeDataServer:
    """One mock transport for both data APIs. `routes` maps a full URL path
    ("/api/v1/equipment/stock", "/v2/heading/summary") to a JSON body, a
    (status, body) tuple, an Exception to raise, or a callable(request)."""

    CORE_BASE = "http://core.test/api/v1"
    V2_BASE = "http://fastapi.test"

    def __init__(self, routes: dict[str, Any] | None = None):
        self.routes: dict[str, Any] = dict(routes or {})
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        spec = self.routes.get(request.url.path)
        if callable(spec) and not isinstance(spec, type):
            spec = spec(request)
        if isinstance(spec, httpx.Response):
            return spec
        if isinstance(spec, Exception):
            raise spec
        if spec is None:
            return httpx.Response(404, json={"title": "Not Found", "status": 404})
        if isinstance(spec, tuple):
            status, body = spec
            return httpx.Response(status, json=body)
        return httpx.Response(200, json=spec)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def core(self) -> Any:
        from src.connectbot.core_client import CoreClient

        return CoreClient(self.CORE_BASE, "core-key", timeout_seconds=1, max_retries=0, transport=self.transport)

    def v2(self) -> Any:
        from src.connectbot.v2_client import V2Client

        return V2Client(self.V2_BASE, "fast-key", timeout_seconds=1, max_retries=0, transport=self.transport)


@pytest.fixture
def data_server() -> FakeDataServer:
    return FakeDataServer()


# --- evidence helpers ---------------------------------------------------------


def make_evidence(
    key: str,
    data: Any,
    *,
    tool: str | None = None,
    source: str | None = None,
    params: dict[str, Any] | None = None,
    as_of: str = "2026-10-07T14:30:00",
    rows: int = 1,
) -> Any:
    from src.connectbot.answer_spec import Evidence

    tool = tool or key.split("#", 1)[0]
    if source is None:
        source = "computed" if tool == "code_execution" else ("v2" if tool.startswith("v2_") else "core")
    return Evidence(key=key, tool=tool, source=source, params=params or {}, data=data, as_of=as_of, rows=rows)  # type: ignore[arg-type]


def as_evidence(mapping: dict[str, Any]) -> dict[str, Any]:
    """{"key": raw data} -> {"key": Evidence}; Evidence values pass through."""
    from src.connectbot.answer_spec import Evidence

    return {k: v if isinstance(v, Evidence) else make_evidence(k, v) for k, v in mapping.items()}
