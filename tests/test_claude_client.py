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


def _call(client: ClaudeClient, container: str | None = None) -> Any:
    return client.create(
        system=[{"type": "text", "text": "sys"}],
        tools=[{"name": "t", "description": "d", "input_schema": {"type": "object"}}],
        messages=[{"role": "user", "content": "hi"}],
        container=container,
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
    assert sent["cache_control"] == {"type": "ephemeral"}
    assert "tool_choice" not in sent


def test_container_is_passed_only_when_set() -> None:
    fake = FakeClaude([text_message("a"), text_message("b")])
    client = _client(fake)
    _call(client)
    _call(client, container="container_1")
    assert "container" not in fake.requests[0]
    assert fake.requests[1]["container"] == "container_1"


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
