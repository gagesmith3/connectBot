"""
Configuration management for Connect Bot
"""

from __future__ import annotations

import os

EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")


_OFF = {"0", "false", "no", "off"}


class BotSettings:
    """Settings for the Connect Bot, loaded from environment variables"""

    def __init__(
        self,
        slack_bot_token: str,
        slack_signing_secret: str,
        slack_app_token: str = "",
        internal_api_token: str = "",
        notification_server_enabled: bool = False,
        notification_server_host: str = "0.0.0.0",
        notification_server_port: int = 3010,
        slack_notification_channels: dict[str, str] | None = None,
        woocommerce_webhook_secret: str = "",
        woocommerce_order_admin_url_template: str = "",
        fastapi_base_url: str = "http://localhost:8100",
        fastapi_api_key: str = "",
        sales_access_users: set[str] | None = None,
        agent_history_window: int = 6,
        log_level: str = "INFO",
        log_file: str = "logs/connectbot.log",
        use_socket_mode: bool = True,
        server_port: int = 3000,
        ssl_cert_file: str | None = None,
        ssl_key_file: str | None = None,
        anthropic_api_key: str = "",
        claude_model: str = "claude-sonnet-5-5",
        claude_effort: str = "low",
        claude_max_rounds: int = 6,
        claude_deadline_seconds: float = 30.0,
        claude_max_fetches: int = 3,
        question_max_dollars: float = 0.10,
        planner_model: str = "claude-haiku-5-5",
        fast_model: str = "claude-haiku-5-5",
        core_base_url: str = "http://127.0.0.1:9090/api/v1",
        core_api_key: str = "",
        data_timeout_seconds: float = 15.0,
        question_log_file: str = "logs/questions.jsonl",
        sign_url: str = "",
        sign_max_brightness_percent: int = 100,
        slack_native_tables: bool = True,
    ):
        self.slack_bot_token = slack_bot_token
        self.slack_signing_secret = slack_signing_secret
        self.slack_app_token = slack_app_token  # Required for Socket Mode
        self.internal_api_token = internal_api_token
        self.notification_server_enabled = notification_server_enabled
        self.notification_server_host = notification_server_host
        self.notification_server_port = notification_server_port
        self.slack_notification_channels = slack_notification_channels or {}
        self.woocommerce_webhook_secret = woocommerce_webhook_secret
        self.woocommerce_order_admin_url_template = woocommerce_order_admin_url_template
        self.fastapi_base_url = fastapi_base_url
        self.fastapi_api_key = fastapi_api_key
        self.sales_access_users = sales_access_users or set()
        self.agent_history_window = agent_history_window
        self.log_level = log_level
        self.log_file = log_file
        self.use_socket_mode = use_socket_mode
        self.server_port = server_port
        self.ssl_cert_file = ssl_cert_file
        self.ssl_key_file = ssl_key_file
        self.anthropic_api_key = anthropic_api_key
        self.claude_model = claude_model
        if claude_effort not in EFFORT_LEVELS:
            raise ValueError(f"CLAUDE_EFFORT must be one of {', '.join(EFFORT_LEVELS)}")
        self.claude_effort = claude_effort
        self.claude_max_rounds = claude_max_rounds
        self.claude_deadline_seconds = claude_deadline_seconds
        self.claude_max_fetches = claude_max_fetches
        self.question_max_dollars = question_max_dollars
        self.planner_model = planner_model
        self.fast_model = fast_model
        self.slack_native_tables = slack_native_tables
        self.core_base_url = core_base_url.rstrip("/")
        self.core_api_key = core_api_key
        self.data_timeout_seconds = data_timeout_seconds
        self.question_log_file = question_log_file
        self.sign_url = sign_url.rstrip("/")  # blank = the sign tool is off
        self.sign_max_brightness_percent = sign_max_brightness_percent

    # Keys, tokens and secrets stay out of every repr, log line and trace.
    _SECRET_FIELDS = frozenset(
        {
            "slack_bot_token",
            "slack_signing_secret",
            "slack_app_token",
            "internal_api_token",
            "woocommerce_webhook_secret",
            "fastapi_api_key",
            "anthropic_api_key",
            "core_api_key",
        }
    )

    def __repr__(self) -> str:
        shown = {
            k: ("<set>" if v else "<unset>") if k in self._SECRET_FIELDS else v
            for k, v in vars(self).items()
            if k != "sales_access_users"
        }
        shown["sales_access_users"] = f"<{len(self.sales_access_users)} users>"
        return f"BotSettings({shown})"

    @classmethod
    def from_env(cls, require_slack: bool = True) -> BotSettings:
        """Load settings from environment variables. The command-line runner
        passes require_slack=False: it never talks to Slack."""

        slack_bot_token = os.getenv("SLACK_BOT_TOKEN", "")
        if require_slack and not slack_bot_token:
            raise ValueError("SLACK_BOT_TOKEN environment variable is required")

        slack_signing_secret = os.getenv("SLACK_SIGNING_SECRET", "")
        if require_slack and not slack_signing_secret:
            raise ValueError("SLACK_SIGNING_SECRET environment variable is required")

        # Optional settings
        slack_app_token = os.getenv("SLACK_APP_TOKEN", "")
        internal_api_token = os.getenv("CONNECTBOT_INTERNAL_API_TOKEN", "").strip()
        notification_requested = os.getenv("ENABLE_NOTIFICATION_BRIDGE", "true").lower() == "true"
        notification_server_enabled = notification_requested and bool(internal_api_token)
        notification_server_host = os.getenv("NOTIFICATION_SERVER_HOST", "0.0.0.0")
        notification_server_port = int(os.getenv("NOTIFICATION_SERVER_PORT", "3010"))
        slack_notification_channels = {
            key: value
            for key, value in {
                "default": os.getenv("SLACK_NOTIFY_CHANNEL_DEFAULT", "").strip(),
                "equipment": os.getenv("SLACK_NOTIFY_CHANNEL_EQUIPMENT", "").strip(),
                "livewire": os.getenv("SLACK_NOTIFY_CHANNEL_LIVEWIRE", "").strip(),
                "heading": os.getenv("SLACK_NOTIFY_CHANNEL_HEADING", "").strip(),
                "marketplace": os.getenv("SLACK_NOTIFY_CHANNEL_MARKETPLACE", "").strip(),
                "orders": os.getenv("SLACK_NOTIFY_CHANNEL_ORDERS", "").strip(),
                "ops": os.getenv("SLACK_NOTIFY_CHANNEL_OPS", "").strip(),
                "secondary": os.getenv("SLACK_NOTIFY_CHANNEL_SECONDARY", "").strip(),
                "shipping": os.getenv("SLACK_NOTIFY_CHANNEL_SHIPPING", "").strip(),
            }.items()
            if value
        }
        woocommerce_webhook_secret = os.getenv("WOOCOMMERCE_WEBHOOK_SECRET", "").strip()
        woocommerce_order_admin_url_template = os.getenv(
            "WOOCOMMERCE_ORDER_ADMIN_URL_TEMPLATE",
            "",
        ).strip()
        fastapi_base_url = os.getenv("FASTAPI_BASE_URL", "http://localhost:8100")
        fastapi_api_key = os.getenv("FASTAPI_API_KEY", "")
        sales_access_users = {user.strip() for user in os.getenv("SALES_ACCESS_USERS", "").split(",") if user.strip()}
        agent_history_window = int(os.getenv("AGENT_HISTORY_WINDOW", "6"))
        log_level = os.getenv("LOG_LEVEL", "INFO")
        log_file = os.getenv("LOG_FILE", "logs/connectbot.log")
        use_socket_mode = os.getenv("USE_SOCKET_MODE", "true").lower() == "true"
        server_port = int(os.getenv("SERVER_PORT", "3000"))
        ssl_cert_file = os.getenv("SSL_CERT_FILE")
        ssl_key_file = os.getenv("SSL_KEY_FILE")
        anthropic_api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        claude_model = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5").strip() or "claude-sonnet-5-5"
        claude_effort = os.getenv("CLAUDE_EFFORT", "low").strip().lower() or "low"
        claude_max_rounds = int(os.getenv("CLAUDE_MAX_ROUNDS", "6"))
        claude_deadline_seconds = float(os.getenv("CLAUDE_DEADLINE_SECONDS", "30"))
        claude_max_fetches = int(os.getenv("CLAUDE_MAX_FETCHES", "3"))
        question_max_dollars = float(os.getenv("QUESTION_MAX_DOLLARS", "0.10"))
        planner_model = os.getenv("PLANNER_MODEL", "claude-haiku-5-5").strip() or "claude-haiku-5-5"
        # Blank turns the fast explainer off: every answer then comes from CLAUDE_MODEL.
        fast_model = os.getenv("FAST_MODEL", "claude-haiku-5-5").strip()
        core_base_url = os.getenv("CORE_BASE_URL", "http://127.0.0.1:9090/api/v1").strip()
        core_api_key = os.getenv("CORE_API_KEY", "").strip()
        data_timeout_seconds = float(os.getenv("DATA_TIMEOUT_SECONDS", "15"))
        question_log_file = os.getenv("QUESTION_LOG_FILE", "logs/questions.jsonl").strip()
        sign_url = os.getenv("SIGN_URL", "").strip()
        # Off falls back to the monospace code-block table.
        slack_native_tables = os.getenv("SLACK_NATIVE_TABLES", "true").strip().lower() not in _OFF
        sign_max_brightness_percent = int(os.getenv("SIGN_MAX_BRIGHTNESS_PERCENT", "100"))

        if require_slack and use_socket_mode and not slack_app_token:
            raise ValueError("SLACK_APP_TOKEN is required when USE_SOCKET_MODE=true")

        return cls(
            slack_bot_token=slack_bot_token,
            slack_signing_secret=slack_signing_secret,
            slack_app_token=slack_app_token,
            internal_api_token=internal_api_token,
            notification_server_enabled=notification_server_enabled,
            notification_server_host=notification_server_host,
            notification_server_port=notification_server_port,
            slack_notification_channels=slack_notification_channels,
            woocommerce_webhook_secret=woocommerce_webhook_secret,
            woocommerce_order_admin_url_template=woocommerce_order_admin_url_template,
            fastapi_base_url=fastapi_base_url,
            fastapi_api_key=fastapi_api_key,
            sales_access_users=sales_access_users,
            agent_history_window=agent_history_window,
            log_level=log_level,
            log_file=log_file,
            use_socket_mode=use_socket_mode,
            server_port=server_port,
            ssl_cert_file=ssl_cert_file,
            ssl_key_file=ssl_key_file,
            anthropic_api_key=anthropic_api_key,
            claude_model=claude_model,
            claude_effort=claude_effort,
            claude_max_rounds=claude_max_rounds,
            claude_deadline_seconds=claude_deadline_seconds,
            claude_max_fetches=claude_max_fetches,
            question_max_dollars=question_max_dollars,
            planner_model=planner_model,
            fast_model=fast_model,
            core_base_url=core_base_url,
            core_api_key=core_api_key,
            data_timeout_seconds=data_timeout_seconds,
            question_log_file=question_log_file,
            sign_url=sign_url,
            sign_max_brightness_percent=sign_max_brightness_percent,
            slack_native_tables=slack_native_tables,
        )
