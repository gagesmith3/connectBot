"""Shared test doubles. Nothing here touches the network.

Claude is faked at the SDK boundary (FakeClaude returns real BetaMessage
objects); the Core API and FastAPI /v2 are faked with one httpx.MockTransport
behind the real GET-only clients, so tests exercise the bot's actual requests.
"""

from __future__ import annotations

import sys
from datetime import date
from typing import Any

import httpx
import pytest

from src.connectbot.config import BotSettings

FROZEN_TODAY = date(2026, 10, 7)  # a Wednesday


def make_settings(**overrides: Any) -> BotSettings:
    values: dict[str, Any] = {"slack_bot_token": "xoxb-test", "slack_signing_secret": "s" * 32}
    values.update(overrides)
    return BotSettings(**values)


class _FrozenDate(date):
    @classmethod
    def today(cls) -> date:  # type: ignore[override]
        return FROZEN_TODAY


@pytest.fixture(autouse=True)
def frozen_today(monkeypatch: pytest.MonkeyPatch) -> date:
    """Every test sees 2026-10-07 as today (short dates in replies and labels).

    Patches `date` in every connectbot module that imported it, so the fixture
    survives code moving between modules.
    """
    for name, module in list(sys.modules.items()):
        if name.startswith("src.connectbot") and getattr(module, "date", None) is date:
            monkeypatch.setattr(module, "date", _FrozenDate)
    return FROZEN_TODAY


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
