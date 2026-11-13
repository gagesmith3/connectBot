"""ClaudeClient: the exact request shape, and SDK errors mapped to two kinds."""

from __future__ import annotations

import logging
from typing import Any

import anthropic
import httpx
import pytest

from src.connectbot.claude_client import BETAS, ClaudeClient, ClaudeRequestError, ClaudeUnavailable
from tests.conftest import FakeClaude, text_message


def _client(fake: FakeClaude, effort: str = "medium") -> ClaudeClient:
    return ClaudeClient(fake, model="claude-opus-5-5", effort=effort)


def _call(client: ClaudeClient) -> Any:
    return client.create(
        system=[{"type": "text", "text": "sys"}],
        tools=[{"name": "t", "description": "d", "input_schema": {"type": "object"}}],
        messages=[{"role": "user", "content": "hi"}],
    )


def test_create_sends_the_pinned_request() -> None:
    fake = FakeClaude([text_message("hello")])
    reply = _call(_client(fake, effort="high"))

    sent = fake.requests[0]
    assert reply.content[0].text == "hello"
    assert sent["model"] == "claude-opus-5-5"
    assert sent["max_tokens"] == 16000
    assert sent["output_config"] == {"effort": "high"}
    assert sent["thinking"] == {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "error"}}
    assert sent["betas"] == BETAS
    assert "server-side-fallback-2026-07-01" in BETAS and "thinking-binding-controls-2026-08-01" in BETAS
    assert sent["fallbacks"] == "default"
    assert "tool_choice" not in sent


def test_cache_breakpoint_sits_on_the_system_prompt_not_the_request() -> None:
    """Every question ends in unique text, so a request-level marker writes an entry nobody reads."""
    fake = FakeClaude([text_message("hello"), text_message("hello")])
    system = [{"type": "text", "text": "rules"}, {"type": "text", "text": "more rules"}]
    for client in (_client(fake), ClaudeClient(fake, model="claude-haiku-5-5", effort="low", thinking=False)):
        client.create(system=system, messages=[{"role": "user", "content": "hi"}])
    for sent in fake.requests:
        assert "cache_control" not in sent
        assert "cache_control" not in sent["system"][0]
        assert sent["system"][1] == {"type": "text", "text": "more rules", "cache_control": {"type": "ephemeral"}}
    assert system == [{"type": "text", "text": "rules"}, {"type": "text", "text": "more rules"}]


def test_planner_mode_turns_thinking_off_and_asks_for_json() -> None:
    fake = FakeClaude([text_message('{"calls": []}')])
    planner = ClaudeClient(fake, model="claude-haiku-5-5", effort="low", thinking=False, max_tokens=2000)
    schema = {"type": "object", "properties": {}, "additionalProperties": False}
    planner.create(
        system=[{"type": "text", "text": "sys"}], messages=[{"role": "user", "content": "q"}], output_format=schema
    )
    sent = fake.requests[0]
    assert sent["model"] == "claude-haiku-5-5" and sent["max_tokens"] == 2000
    assert sent["thinking"] == {"type": "disabled"}
    assert sent["output_config"] == {"effort": "low", "format": {"type": "json_schema", "schema": schema}}
    for absent in ("betas", "fallbacks", "tools", "container"):
        assert absent not in sent, absent


def _status_error(cls: type[anthropic.APIStatusError], status: int) -> anthropic.APIStatusError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(status, request=request, headers={"request-id": "req_test"})
    return cls("boom", response=response, body=None)


@pytest.mark.parametrize(
    "error",
    [
        _status_error(anthropic.RateLimitError, 429),
        _status_error(anthropic.InternalServerError, 529),
        anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com")),
        anthropic.APITimeoutError(request=httpx.Request("POST", "https://api.anthropic.com")),
    ],
)
def test_transient_errors_map_to_unavailable(error: Exception) -> None:
    with pytest.raises(ClaudeUnavailable):
        _call(_client(FakeClaude([error])))


@pytest.mark.parametrize(
    "error",
    [
        _status_error(anthropic.BadRequestError, 400),
        _status_error(anthropic.AuthenticationError, 401),
        _status_error(anthropic.PermissionDeniedError, 403),
        _status_error(anthropic.NotFoundError, 404),
    ],
)
def test_request_errors_map_to_request_error(error: Exception) -> None:
    with pytest.raises(ClaudeRequestError):
        _call(_client(FakeClaude([error])))


def test_errors_are_logged_with_request_id(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    with pytest.raises(ClaudeUnavailable):
        _call(_client(FakeClaude([_status_error(anthropic.RateLimitError, 429)])))
    assert "req_test" in caplog.text
