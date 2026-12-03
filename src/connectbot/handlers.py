"""
Slack event handlers: every question goes to the Claude agent.

A DM (`message` event with channel_type "im") is the only place a user on
SALES_ACCESS_USERS sees dollars; an @mention in a channel never is. Follow-up
history is per channel, thread and user.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime
from typing import Any

import anthropic
from slack_sdk.models.blocks import Block, ContextBlock, DividerBlock, SectionBlock
from slack_sdk.models.blocks.block_elements import MarkdownTextObject

from .agent_loop import Agent
from .catalog import Entry, load_catalog
from .claude_client import ClaudeClient
from .config import BotSettings
from .core_client import CoreClient
from .evidence import TRACE_LIMIT, dev_lines, full_trace
from .gate import for_user
from .history import History
from .question_log import QuestionLog
from .response_formatter import HELP_WORDS, ResponseFormatter
from .sign import SignClient
from .v2_client import V2Client

logger = logging.getLogger(__name__)

_LOADING_FRAMES = (".", "..", "...")
_ANIMATION_STOP_SECONDS = 5.0
_DEV_PREFIX = "[DEV]"
_DEV_FULL_PREFIX = "[DEV FULL]"
PLANNER_MAX_TOKENS = 2000
CRASHED = "Something went wrong answering that; the error is logged. Try again, or rephrase."


def build_agent(
    settings: BotSettings,
    *,
    sdk: Any | None = None,
    core: CoreClient | None = None,
    v2: V2Client | None = None,
    entries: list[Entry] | None = None,
    clock: Callable[[], datetime] = datetime.now,
    sign: SignClient | None = None,
) -> Agent:
    """The production Agent; tests pass fakes for the SDK and data clients."""
    if sdk is None:
        sdk = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    if core is None:
        core = CoreClient(settings.core_base_url, settings.core_api_key, timeout_seconds=settings.data_timeout_seconds)
    if v2 is None:
        v2 = V2Client(
            settings.fastapi_base_url, settings.fastapi_api_key, timeout_seconds=settings.data_timeout_seconds
        )
    if sign is None and settings.sign_url:
        sign = SignClient(settings.sign_url, max_brightness_percent=settings.sign_max_brightness_percent)
    return Agent(
        sign=sign,
        planner=ClaudeClient(
            sdk, model=settings.planner_model, effort="low", thinking=False, max_tokens=PLANNER_MAX_TOKENS
        ),
        claude=ClaudeClient(sdk, model=settings.claude_model, effort=settings.claude_effort),
        fast=(
            ClaudeClient(sdk, model=settings.fast_model, effort=settings.claude_effort, thinking=False)
            if settings.fast_model
            else None
        ),
        core=core,
        v2=v2,
        entries=entries if entries is not None else load_catalog()[0],
        settings=settings,
        question_log=QuestionLog(settings.question_log_file),
        clock=clock,
    )


def _dev_mode(text: str) -> tuple[str | None, str]:
    stripped = text.strip()
    upper = stripped.upper()
    if upper.startswith(_DEV_FULL_PREFIX):
        return "dev_full", stripped[len(_DEV_FULL_PREFIX) :].strip()
    if upper.startswith(_DEV_PREFIX):
        return "dev", stripped[len(_DEV_PREFIX) :].strip()
    return None, stripped


def _with_dev_blocks(blocks: list[Block], dev_info: dict[str, Any]) -> list[Block]:
    lines = dev_lines(dev_info)
    if not lines:
        return blocks
    text = "\n".join(lines)[:TRACE_LIMIT]
    return [*blocks[:47], DividerBlock(), ContextBlock(elements=[MarkdownTextObject(text=text)])]


def _post_full_trace(client: Any, channel: str, thread_ts: str | None, trace: str) -> None:
    try:
        client.chat_postMessage(
            channel=channel,
            thread_ts=thread_ts,
            text="DEV FULL trace",
            blocks=[SectionBlock(text="*DEV FULL trace*\n```" + trace + "```")],
        )
    except Exception as error:
        logger.warning("Unable to post DEV FULL trace: %s", error)


def _post_loading(client: Any, channel: str) -> Any | None:
    """The placeholder reply (a SlackResponse; read with .get), or None."""
    try:
        response = client.chat_postMessage(channel=channel, text="...", blocks=ResponseFormatter.format_loading("..."))
        if response.get("ok"):
            return response
    except Exception as error:
        logger.warning("Unable to post loading message: %s", error)
    return None


def _start_animation(
    client: Any, channel: str, placeholder: Any | None, interval: float = 1.5
) -> Callable[[], None] | None:
    if not placeholder or not placeholder.get("ts"):
        return None
    stop = threading.Event()

    def _animate() -> None:
        frame = 0
        while not stop.wait(interval):
            frame = (frame + 1) % len(_LOADING_FRAMES)
            try:
                client.chat_update(
                    channel=channel,
                    ts=placeholder["ts"],
                    text=_LOADING_FRAMES[frame],
                    blocks=ResponseFormatter.format_loading(_LOADING_FRAMES[frame]),
                )
            except Exception as error:
                logger.debug("Loading animation update skipped: %s", error)
                break

    thread = threading.Thread(target=_animate, name="loading-animation", daemon=True)
    thread.start()

    def _stop() -> None:
        """Stop, and wait for a frame already on its way to Slack: if it landed after the
        answer it would overwrite it and leave the message stuck on the dots."""
        stop.set()
        thread.join(timeout=_ANIMATION_STOP_SECONDS)

    return _stop


def _finalize(
    client: Any,
    channel: str,
    placeholder: Any | None,
    text: str,
    blocks: list[Block],
    stop_animation: Callable[[], None] | None,
) -> None:
    if stop_animation is not None:
        stop_animation()
    if placeholder and placeholder.get("ts"):
        try:
            client.chat_update(channel=channel, ts=placeholder["ts"], text=text, blocks=blocks)
            return
        except Exception as error:
            logger.warning("Unable to update loading message: %s", error)
    client.chat_postMessage(channel=channel, text=text, blocks=blocks)
    if placeholder and placeholder.get("ts"):
        try:
            client.chat_delete(channel=channel, ts=placeholder["ts"])  # don't leave "..." behind
        except Exception as error:
            logger.warning("Unable to remove loading message: %s", error)


def setup_handlers(
    app: Any,
    settings: BotSettings,
    *,
    agent: Agent | None = None,
    history: History | None = None,
) -> None:
    """Register the Slack handlers. `agent` and `history` are injectable for tests."""
    entries = load_catalog()[0]
    agent = agent or build_agent(settings, entries=entries)
    history = history or History(window=settings.agent_history_window)

    def answer(client: Any, *, channel: str, thread_ts: str | None, user_id: str, is_dm: bool, text: str) -> None:
        mode, question = _dev_mode(text)
        if not question:
            return
        audience = for_user(user_id, is_dm, settings.sales_access_users)
        logger.info("Question from %s (dm=%s, dev=%s): %s", user_id or "unknown", is_dm, mode or "off", question)

        if question.lower() in HELP_WORDS:
            help_text = ResponseFormatter.help_text(entries, audience.sales)
            client.chat_postMessage(channel=channel, text=help_text, blocks=ResponseFormatter.format_chat(help_text))
            return

        placeholder = _post_loading(client, channel)
        stop_animation = _start_animation(client, channel, placeholder)
        try:
            key = history.key(channel, thread_ts, user_id)
            result = agent.answer(question, audience, history.get(key))
            if result.outcome != "error":
                history.add(key, question, result.text)
            blocks = _with_dev_blocks(result.blocks, result.dev_info) if mode else result.blocks
            _finalize(client, channel, placeholder, result.text, blocks, stop_animation)
            if mode == "dev_full":
                trace = full_trace(result.dev_info, result.evidence)
                _post_full_trace(client, channel, thread_ts or (placeholder or {}).get("ts"), trace)
        except Exception:
            logger.exception("Error answering %s", user_id or "unknown")
            _finalize(client, channel, placeholder, CRASHED, ResponseFormatter.format_chat(CRASHED), stop_animation)

    @app.event("app_mention")
    def handle_app_mention(body: dict[str, Any], client: Any, say: Any, logger: Any) -> None:
        event = body["event"]
        answer(
            client,
            channel=event["channel"],
            thread_ts=event.get("thread_ts"),
            user_id=event.get("user", ""),
            is_dm=False,
            text=event.get("text", "").split(">", 1)[-1],
        )

    @app.event("message")
    def handle_message(event: dict[str, Any], client: Any, say: Any, logger: Any) -> None:
        if event.get("bot_id") or event.get("subtype"):
            return  # bot messages, edits, deletions
        answer(
            client,
            channel=event["channel"],
            thread_ts=event.get("thread_ts"),
            user_id=event.get("user", ""),
            is_dm=event.get("channel_type") == "im",
            text=event.get("text", ""),
        )
