"""
connectBot — Slack bot for business operations queries

Answers ops questions with Claude over two read-only data sources: the Connect
Core API (live, :9090) and connectFastAPI /v2 (compute snapshots, :8100).

Usage:
    cp .env.example .env        # fill in SLACK_BOT_TOKEN, SLACK_SIGNING_SECRET, etc.
    pip install -r requirements.txt
    python main.py
"""

from __future__ import annotations

import logging
import threading

from dotenv import load_dotenv

load_dotenv()

import uvicorn
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

from src.connectbot.catalog import load_catalog
from src.connectbot.config import BotSettings
from src.connectbot.handlers import setup_handlers
from src.connectbot.notification_bridge import create_notification_app
from src.connectbot.utils.logging_setup import setup_logging

_settings: BotSettings = BotSettings.from_env()

# Initialize Slack app
slack_app = App(
    token=_settings.slack_bot_token,
    signing_secret=_settings.slack_signing_secret,
)

# Setup logging
setup_logging(_settings)
logger = logging.getLogger(__name__)

# Register all event handlers
setup_handlers(slack_app, _settings)


def _start_notification_bridge() -> threading.Thread | None:
    if not _settings.notification_server_enabled:
        if _settings.internal_api_token:
            logger.info("Notification bridge disabled by configuration")
        else:
            logger.info("Notification bridge disabled because CONNECTBOT_INTERNAL_API_TOKEN is not set")
        return None

    api = create_notification_app(_settings, slack_app.client)

    def _run() -> None:
        logger.info(
            "Starting Connect Bot notification bridge on %s:%s",
            _settings.notification_server_host,
            _settings.notification_server_port,
        )
        uvicorn.run(
            api,
            host=_settings.notification_server_host,
            port=_settings.notification_server_port,
            ssl_keyfile=_settings.ssl_key_file,
            ssl_certfile=_settings.ssl_cert_file,
            log_level="info",
        )

    thread = threading.Thread(target=_run, name="connectbot-notification-bridge", daemon=True)
    thread.start()
    return thread


def main():
    """Start the bot"""
    logger.info("Starting Connect Bot...")
    logger.info("Core API: %s | FastAPI /v2: %s", _settings.core_base_url, _settings.fastapi_base_url)
    logger.info("Using event mode: %s", "Socket Mode" if _settings.use_socket_mode else "HTTP Server")
    logger.info(
        "Model %s (effort %s); per question at most %s rounds, %s endpoint calls, %ss, $%.2f; %s catalogued tools",
        _settings.claude_model,
        _settings.claude_effort,
        _settings.claude_max_rounds,
        _settings.claude_max_tool_calls,
        _settings.claude_deadline_seconds,
        _settings.question_max_dollars,
        len(load_catalog()[0]),
    )

    if _settings.use_socket_mode:
        _start_notification_bridge()
        # Socket mode for local development
        handler = SocketModeHandler(slack_app, _settings.slack_app_token)
        handler.start()
    else:
        # HTTP server mode (for production with ngrok/tunnel)
        from slack_bolt.adapter.fastapi import SlackRequestHandler

        slack_handler = SlackRequestHandler(slack_app)
        api = create_notification_app(_settings, slack_app.client, slack_handler)

        logger.info(f"Starting HTTP server on 0.0.0.0:{_settings.server_port}")
        uvicorn.run(
            api,
            host="0.0.0.0",
            port=_settings.server_port,
            ssl_keyfile=_settings.ssl_key_file,
            ssl_certfile=_settings.ssl_cert_file,
        )


if __name__ == "__main__":
    main()
