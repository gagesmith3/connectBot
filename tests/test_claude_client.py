"""ClaudeClient: the exact request shape, and SDK errors mapped to two kinds."""

from __future__ import annotations

import logging
from typing import Any

import anthropic
import httpx
import pytest

from src.connectbot.claude_client import (
    BETAS,
    ClaudeBudgetReached,
    ClaudeClient,
    ClaudeRequestError,
    ClaudeUnavailable,
)
from tests.conftest import FakeClaude, text_message

TOOL = {"name": "t", "description": "d", "input_schema": {"type": "object"}}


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
    for client in (_client(fake), _client(fake, effort="low")):
        client.create(system=system, messages=[{"role": "user", "content": "hi"}], tools=[TOOL])
    for sent in fake.requests:
        assert "cache_control" not in sent
        assert "cache_control" not in sent["system"][0]
        assert sent["system"][1] == {"type": "text", "text": "more rules", "cache_control": {"type": "ephemeral"}}
    assert system == [{"type": "text", "text": "rules"}, {"type": "text", "text": "more rules"}]


def test_every_request_uses_adaptive_thinking_and_sends_tools() -> None:
    fake = FakeClaude([text_message("hello")])
    ClaudeClient(fake, model="claude-sonnet-5-5", effort="low", max_tokens=4000).create(
        system=[{"type": "text", "text": "sys"}], messages=[{"role": "user", "content": "q"}], tools=[TOOL]
    )
    sent = fake.requests[0]
    assert sent["model"] == "claude-sonnet-5-5" and sent["max_tokens"] == 4000
    assert sent["thinking"] == {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "error"}}
    assert sent["output_config"] == {"effort": "low"}
    assert sent["tools"] == [TOOL] and sent["betas"] == BETAS and sent["fallbacks"] == "default"
    for absent in ("tool_choice", "container"):
        assert absent not in sent, absent


def test_workspace_spend_limit_is_budget_reached() -> None:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    message = "You have reached your specified workspace API usage limits. You will regain access on 2027-01-01."
    error = anthropic.BadRequestError(message, response=httpx.Response(400, request=request), body=None)
    with pytest.raises(ClaudeBudgetReached):
        _call(_client(FakeClaude([error])))


def test_tier_spend_cap_is_budget_reached() -> None:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    body = {
        "type": "error",
        "error": {"type": "rate_limit_error", "details": {"error_code": "enforced_spend_limit_reached"}},
    }
    error = anthropic.RateLimitError("limit", response=httpx.Response(429, request=request), body=body)
    with pytest.raises(ClaudeBudgetReached):
        _call(_client(FakeClaude([error])))


def test_an_ordinary_bad_request_or_rate_limit_is_not_budget_reached() -> None:
    with pytest.raises(ClaudeRequestError) as bad:
        _call(_client(FakeClaude([_status_error(anthropic.BadRequestError, 400)])))
    assert not isinstance(bad.value, ClaudeBudgetReached)
    with pytest.raises(ClaudeUnavailable):
        _call(_client(FakeClaude([_status_error(anthropic.RateLimitError, 429)])))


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
