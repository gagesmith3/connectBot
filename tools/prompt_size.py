"""
How big is the prompt every question carries? Counted by Claude, for free.

Builds the same system prompt (rules + map) and tool list the bot sends, for an
open asker and for a sales asker, and asks the token-counting endpoint for the
input size. Run it after changing the map, the rules or the catalogue, before
any paid run. It sends tool definitions and the prompt, never data, and prints
counts only.

    venv\\Scripts\\python.exe tools\\prompt_size.py --env-file .env
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import anthropic
from dotenv import load_dotenv

from src.connectbot.config import BotSettings
from src.connectbot.handlers import build_agent
from src.connectbot.usage import PRICES

QUESTION = [{"role": "user", "content": "x"}]


def _count(sdk: Any, model: str, system: list[dict[str, Any]], tools: list[dict[str, Any]]) -> int:
    kwargs: dict[str, Any] = {"model": model, "messages": QUESTION}
    if system:
        kwargs["system"] = system
    if tools:
        kwargs["tools"] = tools
    return int(sdk.messages.count_tokens(**kwargs).input_tokens)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--env-file", default=".env")
    args = parser.parse_args(argv)
    load_dotenv(args.env_file)
    settings = BotSettings.from_env(require_slack=False)
    sdk = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    agent = build_agent(settings, sdk=sdk)
    model = settings.claude_model
    system = agent._system
    floor = _count(sdk, model, [], [])

    print(f"model {model}; an empty request counts {floor} tokens")
    print(f"rules: {_count(sdk, model, system[:1], []) - floor}")
    print(f"map:   {_count(sdk, model, system[1:], []) - floor}")
    prices = PRICES.get(model)
    for label, sales in (("open asker", False), ("sales asker", True)):
        tools = agent._tools[sales]
        total = _count(sdk, model, system, tools)
        line = f"{label}: {len(tools)} tools, {total} input tokens (tools + rules + map)"
        if prices is not None:
            _, _, read, write = prices
            line += f"; one cold read ${total * write / 1_000_000:.4f}, one cached read ${total * read / 1_000_000:.4f}"
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
