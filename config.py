"""
config.py — Load, validate, and expose all configuration from environment variables.
"""

import os
import logging
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


class Config:
    """Load all environment variables, validate required keys, and type-cast values."""

    REQUIRED_KEYS: list[str] = [
        "ANTHROPIC_API_KEY",
        "TWITTER_API_KEY",
        "TWITTER_API_SECRET",
        "TWITTER_ACCESS_TOKEN",
        "TWITTER_ACCESS_TOKEN_SECRET",
        "SMTP_USER",
        "SMTP_PASSWORD",
        "APPROVAL_EMAIL",
        "APPROVAL_SECRET",
    ]

    def __init__(self) -> None:
        self._validate_required()

        # Anthropic
        self.anthropic_api_key: str = os.environ["ANTHROPIC_API_KEY"]

        # Twitter / X
        self.twitter_api_key: str = os.environ["TWITTER_API_KEY"]
        self.twitter_api_secret: str = os.environ["TWITTER_API_SECRET"]
        self.twitter_access_token: str = os.environ["TWITTER_ACCESS_TOKEN"]
        self.twitter_access_token_secret: str = os.environ["TWITTER_ACCESS_TOKEN_SECRET"]

        # Email / SMTP
        self.smtp_host: str = os.getenv("SMTP_HOST", "smtp.gmail.com")
        self.smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
        self.smtp_user: str = os.environ["SMTP_USER"]
        self.smtp_password: str = os.environ["SMTP_PASSWORD"]
        self.approval_email: str = os.environ["APPROVAL_EMAIL"]

        # Webhook
        self.webhook_host: str = os.getenv("WEBHOOK_HOST", "0.0.0.0")
        self.webhook_port: int = int(os.getenv("WEBHOOK_PORT", "8642"))
        self.webhook_public_url: str = os.getenv(
            "WEBHOOK_PUBLIC_URL", f"http://localhost:{self.webhook_port}"
        ).rstrip("/")

        # Security
        self.approval_secret: str = os.environ["APPROVAL_SECRET"]

        # Schedule
        self.post_schedule_hours: int = int(os.getenv("POST_SCHEDULE_HOURS", "8"))
        self.approval_timeout_hours: int = int(os.getenv("APPROVAL_TIMEOUT_HOURS", "6"))

        # Options
        self.brand_voice_file: str = os.getenv("BRAND_VOICE_FILE", "brand_voice.txt")
        self.max_tweet_length: int = int(os.getenv("MAX_TWEET_LENGTH", "280"))
        self.redraft_on_reject: bool = os.getenv("REDRAFT_ON_REJECT", "false").lower() == "true"

        # Reply system
        self.reply_interval_hours: int   = int(os.getenv("REPLY_INTERVAL_HOURS", "3"))
        self.replies_per_cycle: int      = int(os.getenv("REPLIES_PER_CYCLE", "3"))
        self.reply_search_hours: int     = int(os.getenv("REPLY_SEARCH_HOURS", "6"))
        self.max_monitored_accounts: int = int(os.getenv("MAX_MONITORED_ACCOUNTS", "15"))
        self.accounts_per_check: int     = int(os.getenv("ACCOUNTS_PER_CHECK", "5"))
        self.api_calls_daily_limit: int  = int(os.getenv("API_CALLS_DAILY_LIMIT", "45"))

    def _validate_required(self) -> None:
        """Fail fast if any required environment variable is missing."""
        missing: list[str] = [k for k in self.REQUIRED_KEYS if not os.getenv(k)]
        if missing:
            raise EnvironmentError(
                "Missing required environment variables:\n"
                + "\n".join(f"  - {k}" for k in missing)
                + "\n\nCopy .env.example to .env and fill in all values."
            )

    def masked(self, value: str) -> str:
        """Return first 8 chars + '...' for safe logging of secrets."""
        if not value:
            return "(empty)"
        return value[:8] + "..." if len(value) > 8 else value + "..."
