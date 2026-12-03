"""
The one place the bot talks to Claude.

One request shape: adaptive thinking, an explicit effort, the tool list, the
server-side refusal fallback, and the history-editing check set to "error" so a
conversation the bot edited by mistake fails loudly. tool_choice is never sent
(auto): Sonnet 5.5 rejects forced tool use while thinking is on. SDK errors are
folded into kinds the agent can act on: try again later, a bug or bad key, or
the spend limit.

Caching: the one breakpoint here sits on the last system block. The cached
prefix is tools, then system, so tools + rules + map are read from cache by
every question from the same kind of asker. The agent adds up to three more
markers on tool results. A request-level (automatic) marker would land after
the question, which is different every time.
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


class ClaudeBudgetReached(ClaudeRequestError):
    """The workspace or organization spend limit is used up; nothing works until it resets."""


_USAGE_LIMIT = "api usage limits"
_SPEND_CAP_CODE = "enforced_spend_limit_reached"


def _spend_limit(error: Exception) -> bool:
    """A spend limit someone set arrives as a 400 whose message names the usage limits; the
    tier's own monthly cap arrives as a 429 with an error code. Neither is worth retrying."""
    if _USAGE_LIMIT in str(getattr(error, "message", "") or error).lower():
        return True
    body = getattr(error, "body", None)
    inner = body.get("error") if isinstance(body, dict) else None
    details = inner.get("details") if isinstance(inner, dict) else None
    return isinstance(details, dict) and details.get("error_code") == _SPEND_CAP_CODE


def _with_breakpoint(system: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not system:
        return system
    return [*system[:-1], {**system[-1], "cache_control": {"type": "ephemeral"}}]


def _request_id(error: Exception) -> str:
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None) or {}
    return str(headers.get("request-id", "-"))


class ClaudeClient:
    def __init__(self, sdk: Any, model: str, effort: str, *, max_tokens: int = MAX_TOKENS) -> None:
        self._sdk = sdk
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens

    def create(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[Any],
        tools: list[dict[str, Any]],
        timeout: float | None = None,
    ) -> Any:
        extra: dict[str, Any] = {} if timeout is None else {"timeout": timeout}
        try:
            return self._sdk.beta.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=_with_breakpoint(system),
                messages=messages,
                tools=tools,
                output_config={"effort": self.effort},
                thinking={"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "error"}},
                betas=BETAS,
                fallbacks="default",
                **extra,
            )
        except (
            anthropic.BadRequestError,
            anthropic.AuthenticationError,
            anthropic.PermissionDeniedError,
            anthropic.NotFoundError,
        ) as error:
            if _spend_limit(error):
                logger.error("Claude spend limit reached (request %s)", _request_id(error))
                raise ClaudeBudgetReached("spend limit") from error
            logger.error("Claude rejected the request (%s, request %s)", type(error).__name__, _request_id(error))
            raise ClaudeRequestError(type(error).__name__) from error
        except anthropic.RateLimitError as error:
            if _spend_limit(error):
                logger.error("Claude monthly spend cap reached (request %s)", _request_id(error))
                raise ClaudeBudgetReached("spend cap") from error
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
