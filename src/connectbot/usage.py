"""
Estimated dollars for Claude calls, from each response's usage block.

Prices are per million tokens (input, output, cache read, 5-minute cache write).
They are estimates for logging and the eval spend cap; the Claude Console bill
is the record. An unknown model is priced at Opus 5.5 rates so the estimate
errs high. Haiku 5.5's long-prompt rate (prompts over 100K tokens) is not
modelled: the bot's prompts stay far below it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
}
_FALLBACK = PRICES["claude-opus-5-5"]


def _tokens(usage: Any, name: str) -> int:
    return int(getattr(usage, name, 0) or 0)


def cost(model: str, usage: Any) -> float:
    inp, out, read, write = PRICES.get(model, _FALLBACK)
    return (
        _tokens(usage, "input_tokens") * inp
        + _tokens(usage, "output_tokens") * out
        + _tokens(usage, "cache_read_input_tokens") * read
        + _tokens(usage, "cache_creation_input_tokens") * write
    ) / 1_000_000


@dataclass
class Spend:
    """Running total for one question."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    dollars: float = 0.0

    def add(self, model: str, usage: Any) -> None:
        if usage is None:
            return
        self.calls += 1
        self.input_tokens += _tokens(usage, "input_tokens")
        self.output_tokens += _tokens(usage, "output_tokens")
        self.cache_read_tokens += _tokens(usage, "cache_read_input_tokens")
        self.cache_write_tokens += _tokens(usage, "cache_creation_input_tokens")
        self.dollars += cost(model, usage)

    def as_dict(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "dollars": round(self.dollars, 5),
        }
