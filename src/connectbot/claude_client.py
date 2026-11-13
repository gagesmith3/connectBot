"""
The one place the bot talks to Claude.

Every request has the same shape: adaptive thinking, an explicit effort, the
server-side refusal fallback, and the history-editing check set to "error" so
a conversation the bot edited by mistake fails loudly instead of quietly
losing Claude's reasoning. SDK errors are folded into two kinds the agent loop
can act on: try again later, or a bug / bad key.
"""

from __future__ import annotations

import logging
from typing import Any

import anthropic

logger = logging.getLogger(__name__)

BETAS = ["server-side-fallback-2026-07-01", "thinking-binding-controls-2026-08-01"]
CODE_EXECUTION_TOOL: dict[str, Any] = {"type": "code_execution_20260521", "name": "code_execution"}
MAX_TOKENS = 16000


class ClaudeUnavailable(RuntimeError):
    """Rate limited, overloaded, a 5xx, or no connection: worth retrying later."""


class ClaudeRequestError(RuntimeError):
    """400/401/403/404: the request or the key is wrong. Retrying will not help."""


def _request_id(error: Exception) -> str:
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None) or {}
    return str(headers.get("request-id", "-"))


class ClaudeClient:
    def __init__(self, sdk: Any, model: str, effort: str) -> None:
        self._sdk = sdk
        self.model = model
        self.effort = effort

    def create(
        self,
        *,
        system: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        messages: list[Any],
        container: str | None,
    ) -> Any:
        extra: dict[str, Any] = {"container": container} if container else {}
        try:
            return self._sdk.beta.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                tools=tools,
                messages=messages,
                thinking={"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "error"}},
                output_config={"effort": self.effort},
                betas=BETAS,
                fallbacks="default",
                cache_control={"type": "ephemeral"},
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
