"""
The one place the bot talks to Claude.

Two request shapes. The explainer (Sonnet) runs with adaptive thinking, an
explicit effort, the server-side refusal fallback, and the history-editing
check set to "error" so a conversation the bot edited by mistake fails loudly.
The planner (Haiku) runs with thinking off and no fallback (Haiku rejects one),
and asks for structured JSON. SDK errors are folded into two kinds the agent
can act on: try again later, or a bug / bad key.

Caching: the one breakpoint sits on the last system block, so tools + system are
read from cache by every question that shares them. A request-level
(automatic) marker would land after the question, which is different every
time: it would write an entry nobody reads and never read the shared part.
"""

from __future__ import annotations

import logging
from typing import Any

import anthropic

logger = logging.getLogger(__name__)

BETAS = ["server-side-fallback-2026-07-01", "thinking-binding-controls-2026-08-01"]
MAX_TOKENS = 16000


class ClaudeUnavailable(RuntimeError):
    """Rate limited, overloaded, a 5xx, or no connection: worth retrying later."""


class ClaudeRequestError(RuntimeError):
    """400/401/403/404: the request or the key is wrong. Retrying will not help."""


def _with_breakpoint(system: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not system:
        return system
    return [*system[:-1], {**system[-1], "cache_control": {"type": "ephemeral"}}]


def _request_id(error: Exception) -> str:
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None) or {}
    return str(headers.get("request-id", "-"))


class ClaudeClient:
    def __init__(
        self, sdk: Any, model: str, effort: str, *, thinking: bool = True, max_tokens: int = MAX_TOKENS
    ) -> None:
        self._sdk = sdk
        self.model = model
        self.effort = effort
        self.thinking = thinking
        self.max_tokens = max_tokens

    def create(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[Any],
        tools: list[dict[str, Any]] | None = None,
        output_format: dict[str, Any] | None = None,
    ) -> Any:
        output_config: dict[str, Any] = {"effort": self.effort}
        if output_format is not None:
            output_config["format"] = {"type": "json_schema", "schema": output_format}
        extra: dict[str, Any] = {}
        if tools:
            extra["tools"] = tools
        if self.thinking:
            extra["thinking"] = {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "error"}}
            extra["betas"] = BETAS
            extra["fallbacks"] = "default"
        else:
            extra["thinking"] = {"type": "disabled"}
        try:
            return self._sdk.beta.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=_with_breakpoint(system),
                messages=messages,
                output_config=output_config,
                **extra,
            )
        except (
            anthropic.BadRequestError,
            anthropic.AuthenticationError,
            anthropic.PermissionDeniedError,
            anthropic.NotFoundError,
        ) as error:
            logger.error("Claude rejected the request (%s, request %s)", type(error).__name__, _request_id(error))
            raise ClaudeRequestError(type(error).__name__) from error
        except anthropic.RateLimitError as error:
            logger.warning("Claude rate limited (request %s)", _request_id(error))
            raise ClaudeUnavailable("rate limited") from error
        except anthropic.APIStatusError as error:
            if error.status_code >= 500:
                logger.warning("Claude server error %s (request %s)", error.status_code, _request_id(error))
                raise ClaudeUnavailable(f"server error {error.status_code}") from error
            logger.error("Claude returned %s (request %s)", error.status_code, _request_id(error))
            raise ClaudeRequestError(f"status {error.status_code}") from error
        except anthropic.APITimeoutError as error:
            logger.warning("Claude request timed out")
            raise ClaudeUnavailable("timeout") from error
        except anthropic.APIConnectionError as error:
            logger.warning("Claude connection failed")
            raise ClaudeUnavailable("connection") from error
