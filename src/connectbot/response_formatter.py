"""
Slack block helpers shared by the renderer and the handlers: section splitting
at Slack's text limit, the loading placeholder, plain messages, and help built
from the tool catalogue.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from slack_sdk.models.blocks import Block, SectionBlock

from .catalog import Entry, capability_summary

# Slack rejects section blocks whose text exceeds 3000 characters.
_SECTION_TEXT_LIMIT = 2900

HELP_WORDS = frozenset({"help", "?", "what can you do", "what can you do?"})


# LLMs slip into markdown bold despite prompting; Slack mrkdwn needs *single*.
_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")


def _split_sections(message: str) -> list[SectionBlock]:
    """Split long text into multiple SectionBlocks at line boundaries."""
    message = _MD_BOLD_RE.sub(r"*\1*", message).strip() or "…"
    if len(message) <= _SECTION_TEXT_LIMIT:
        return [SectionBlock(text=message)]

    blocks: list[SectionBlock] = []
    chunk_lines: list[str] = []
    chunk_len = 0
    for line in message.split("\n"):
        # A single pathological line longer than the limit gets hard-cut.
        while len(line) > _SECTION_TEXT_LIMIT:
            if chunk_lines:
                blocks.append(SectionBlock(text="\n".join(chunk_lines)))
                chunk_lines, chunk_len = [], 0
            blocks.append(SectionBlock(text=line[:_SECTION_TEXT_LIMIT]))
            line = line[_SECTION_TEXT_LIMIT:]
        if chunk_len + len(line) + 1 > _SECTION_TEXT_LIMIT:
            blocks.append(SectionBlock(text="\n".join(chunk_lines)))
            chunk_lines, chunk_len = [], 0
        chunk_lines.append(line)
        chunk_len += len(line) + 1
    if chunk_lines and "\n".join(chunk_lines).strip():
        blocks.append(SectionBlock(text="\n".join(chunk_lines)))
    return blocks


class ResponseFormatter:
    """Slack blocks for everything the agent does not render itself."""

    @staticmethod
    def format_loading(frame: str = "...") -> list[Block]:
        return [SectionBlock(text=frame)]

    @staticmethod
    def format_chat(message: str) -> list[Block]:
        return list(_split_sections(message))

    @staticmethod
    def help_text(entries: Sequence[Entry], audience_sales: bool) -> str:
        return (
            "Here's what I can look up (read-only; I can't change any records):\n"
            f"{capability_summary(entries, audience_sales)}\n\n"
            "Try: _how's heading going today?_ or _how many machines did we sell this week?_"
        )

    @classmethod
    def format_help(cls, entries: Sequence[Entry], audience_sales: bool) -> list[Block]:
        return cls.format_chat(cls.help_text(entries, audience_sales))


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
