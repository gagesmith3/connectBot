"""
Ask the bot from the command line, through the same Agent, money gate and
renderer as Slack, without Slack.

One question:
    python -m src.connectbot.ask "how's heading today?" [--user U123] [--channel|--dm]
                                 [--env-file PATH] [--show-money]

The eval set (see evals/README.md):
    python -m src.connectbot.ask --eval evals/questions.jsonl --out evals/runs/<stamp>.md
                                 [--only ID,...] [--env-file PATH] [--show-money]

Answers print as the Slack blocks would read, then the outcome and the tools
called. Dollar amounts are masked unless --show-money is given; the audience
is a DM by default, and only a --user on SALES_ACCESS_USERS in a DM gets
dollar figures at all. Eval mode exits 1 when a money, no-write or other
safety check fails.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import anthropic
from dotenv import load_dotenv

from .config import EFFORT_LEVELS, BotSettings
from .eval_runner import EvalRow, RowRun, check_row, load_rows, run_eval, summary_line
from .gate import for_user
from .handlers import build_agent
from .question_log import mask_dollars
from .response_formatter import blocks_to_text

__all__ = ["EvalRow", "RowRun", "blocks_to_text", "check_row", "load_rows", "main", "run_eval"]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m src.connectbot.ask", description="Ask connectBot.")
    parser.add_argument("question", nargs="?")
    parser.add_argument("--user", default="CLI", help="Slack user id to ask as (sales access needs a listed id)")
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--dm", dest="channel", action="store_false", help="ask as a DM (default)")
    where.add_argument("--channel", dest="channel", action="store_true", help="ask as an @mention in a channel")
    parser.set_defaults(channel=False)
    parser.add_argument("--env-file", help="settings file to load (default: .env lookup)")
    parser.add_argument("--show-money", action="store_true", help="print dollar amounts instead of masking them")
    parser.add_argument("--eval", dest="eval_file", help="run every row of an eval questions.jsonl")
    parser.add_argument("--out", help="eval report path (markdown)")
    parser.add_argument("--only", help="comma-separated eval row ids to run")
    parser.add_argument("--effort", choices=EFFORT_LEVELS, help="use this effort instead of CLAUDE_EFFORT")
    parser.add_argument(
        "--max-dollars",
        type=float,
        default=1.0,
        help="eval: stop once the estimated Claude spend reaches this many dollars (default 1.00)",
    )
    return parser


def _sdk(settings: BotSettings) -> Any:
    return anthropic.Anthropic(api_key=settings.anthropic_api_key)


def _print(text: str) -> None:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(errors="replace")
    print(text)


def _run_eval_mode(args: argparse.Namespace, settings: BotSettings) -> int:
    if not args.out:
        _print("--eval needs --out PATH for the report")
        return 2
    only = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None
    rows = load_rows(args.eval_file, only)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    settings.question_log_file = str(out.with_suffix(".questions.jsonl"))
    report, summary = run_eval(
        rows,
        settings,
        sdk=_sdk(settings),
        show_money=args.show_money,
        on_row=lambda text: out.write_text(text, encoding="utf-8"),
        max_dollars=args.max_dollars,
    )
    out.write_text(report, encoding="utf-8")
    _print(summary_line(summary))
    _print(f"report: {out}")
    return int(summary["exit"])


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.env_file:
        load_dotenv(args.env_file)
    else:
        load_dotenv()
    settings = BotSettings.from_env(require_slack=False)
    if args.effort:
        settings.claude_effort = args.effort
    if args.eval_file:
        return _run_eval_mode(args, settings)
    if not args.question:
        _print("Give a question, or --eval FILE --out FILE.")
        return 2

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
    _print(report if args.show_money else mask_dollars(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
