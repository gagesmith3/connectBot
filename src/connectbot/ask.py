"""
Ask the bot one question from the command line, through the same Agent, money
gate and renderer as Slack, without Slack.

    python -m src.connectbot.ask "how's heading today?" [--user U123] [--channel|--dm]
                                 [--env-file PATH] [--show-money]

The answer is printed as the Slack blocks would read, then the outcome and the
tools called. Dollar amounts are masked unless --show-money is given; the
audience is a DM by default, and only a --user on SALES_ACCESS_USERS in a DM
gets dollar figures at all.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import Any

from dotenv import load_dotenv

from .config import BotSettings
from .gate import for_user
from .handlers import build_agent
from .question_log import mask_dollars


def blocks_to_text(blocks: Sequence[Any]) -> str:
    """Slack blocks as plain text: sections, KPI fields, context lines, dividers."""
    lines: list[str] = []
    for block in blocks:
        data = block.to_dict() if hasattr(block, "to_dict") else dict(block)
        kind = data.get("type")
        if kind == "divider":
            lines.append("---")
        elif kind == "section":
            if data.get("text"):
                lines.append(data["text"]["text"])
            for item in data.get("fields") or []:
                lines.append(item["text"].replace("\n", ": ", 1))
        elif kind == "context":
            lines.append(" ".join(e.get("text", "") for e in data.get("elements") or []))
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m src.connectbot.ask", description="Ask connectBot one question.")
    parser.add_argument("question")
    parser.add_argument("--user", default="CLI", help="Slack user id to ask as (sales access needs a listed id)")
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--dm", dest="channel", action="store_false", help="ask as a DM (default)")
    where.add_argument("--channel", dest="channel", action="store_true", help="ask as an @mention in a channel")
    parser.set_defaults(channel=False)
    parser.add_argument("--env-file", help="settings file to load (default: .env lookup)")
    parser.add_argument("--show-money", action="store_true", help="print dollar amounts instead of masking them")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.env_file:
        load_dotenv(args.env_file)
    else:
        load_dotenv()
    settings = BotSettings.from_env(require_slack=False)
    agent = build_agent(settings)
    audience = for_user(args.user, not args.channel, settings.sales_access_users)

    result = agent.answer(args.question, audience, [])

    report = "\n".join(
        [
            blocks_to_text(result.blocks),
            "",
            f"outcome: {result.outcome} | tools: {', '.join(result.tools_called) or 'none'}",
        ]
    )
    if not args.show_money:
        report = mask_dollars(report)
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(errors="replace")
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
