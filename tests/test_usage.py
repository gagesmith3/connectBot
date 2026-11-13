"""Pricing a Claude call from its usage block."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.connectbot.usage import Spend, cost


def _usage(inp: int, out: int, read: int | None = 0, write: int | None = 0) -> SimpleNamespace:
    return SimpleNamespace(
        input_tokens=inp, output_tokens=out, cache_read_input_tokens=read, cache_creation_input_tokens=write
    )


def test_haiku_and_sonnet_prices() -> None:
    # Haiku 5.5: $0.10 in, $0.50 out, $0.01 cache read, $0.125 cache write per MTok
    assert cost("claude-haiku-5-5", _usage(1_000_000, 1_000_000, 1_000_000, 1_000_000)) == pytest.approx(0.735)
    # Sonnet 5.5: $2 in, $10 out, $0.10 cache read, $2.50 cache write
    assert cost("claude-sonnet-5-5", _usage(1_000_000, 1_000_000, 1_000_000, 1_000_000)) == pytest.approx(14.6)


def test_missing_cache_fields_and_unknown_model() -> None:
    assert cost("claude-sonnet-5-5", _usage(1000, 100, None, None)) == pytest.approx(0.003)
    # an unknown model is priced at Opus 5.5 rates so the estimate errs high
    assert cost("claude-something-new", _usage(1_000_000, 0)) == pytest.approx(4.0)


def test_spend_adds_calls() -> None:
    spend = Spend()
    spend.add("claude-haiku-5-5", _usage(3000, 200, 0, 0))
    spend.add("claude-sonnet-5-5", _usage(5000, 400, 2000, 0))
    assert spend.calls == 2
    assert spend.input_tokens == 8000 and spend.output_tokens == 600 and spend.cache_read_tokens == 2000
    assert spend.dollars == pytest.approx(0.0003 + 0.0001 + 0.01 + 0.004 + 0.0002)
    assert spend.as_dict()["dollars"] == round(spend.dollars, 5)
