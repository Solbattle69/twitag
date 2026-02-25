"""
main.py — Entry point for the Twitter AI Posting Agent.

Startup sequence:
  1. Load and validate config
  2. Verify brand voice file exists
  3. Create DB tables + seed default account
  4. Verify Anthropic API key
  5. Verify Twitter credentials
  6. Verify SMTP connection
  7. Print startup banner
  8. Start FastAPI webhook server in daemon thread
  9. Start APScheduler (tweet job + reply job)
  10. Block until SIGINT/SIGTERM
"""

import logging
import os
import signal
import sys
import threading
import time
from datetime import datetime, timezone

import uvicorn
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

import agent
import database
import email_sender
import job_runner
import reply_runner
import token_manager
import twitter_client
import webhook_server
from config import Config

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("main")

# Module-level references
_config: Config | None = None
_scheduler: BackgroundScheduler | None = None


# ---------------------------------------------------------------------------
# Default account seeding
# ---------------------------------------------------------------------------


def seed_default_account(cfg: Config) -> None:
    """
    If the accounts table is empty, insert the config-based account as 'Default'.
    This makes the DB the single source of truth from the first run onward.
    """
    accounts = database.get_accounts()
    if not accounts:
        logger.info("No accounts in DB — seeding Default account from config.")
        database.insert_account(
            name="Default",
            twitter_api_key=cfg.twitter_api_key,
            twitter_api_secret=cfg.twitter_api_secret,
            twitter_access_token=cfg.twitter_access_token,
            twitter_access_token_secret=cfg.twitter_access_token_secret,
        )
        logger.info("Default account seeded.")


# ---------------------------------------------------------------------------
# Scheduled jobs
# ---------------------------------------------------------------------------


def scheduled_job() -> None:
    """Main tweet generation job — runs for every active posting account."""
    cfg = _config
    if cfg is None:
        logger.error("Config not initialised — skipping scheduled job.")
        return

    logger.info("=== Tweet scheduled job starting ===")

    try:
        accounts = [a for a in database.get_accounts() if a.get("active")]
    except Exception as exc:
        logger.error("Failed to fetch accounts: %s", exc)
        return

    if not accounts:
        logger.warning("No active accounts — skipping tweet cycle.")
        return

    for account in accounts:
        try:
            job_runner.run_cycle(cfg, account)
        except Exception as exc:
            logger.error("Unhandled error in tweet cycle for %s: %s", account.get("name"), exc)

    logger.info("=== Tweet scheduled job complete ===")


def reply_scheduled_job() -> None:
    """Reply generation job — checks monitored accounts and drafts replies."""
    cfg = _config
    if cfg is None:
        logger.error("Config not initialised — skipping reply job.")
        return

    logger.info("=== Reply scheduled job starting ===")

    try:
        accounts = [a for a in database.get_accounts() if a.get("active")]
    except Exception as exc:
        logger.error("Failed to fetch accounts for reply job: %s", exc)
        return

    if not accounts:
        logger.warning("No active posting accounts — skipping reply cycle.")
        return

    for account in accounts:
        try:
            reply_runner.run_reply_cycle(cfg, account)
        except Exception as exc:
            logger.error(
                "Unhandled error in reply cycle for %s: %s", account.get("name"), exc
            )

    logger.info("=== Reply scheduled job complete ===")


# ---------------------------------------------------------------------------
# Startup verifications
# ---------------------------------------------------------------------------


def _verify_brand_voice(cfg: Config) -> None:
    if not os.path.exists(cfg.brand_voice_file):
        logger.critical(
            "Brand voice file not found: '%s' — set BRAND_VOICE_FILE in .env",
            cfg.brand_voice_file,
        )
        sys.exit(1)
    logger.info("Brand voice file verified: %s", cfg.brand_voice_file)


def _verify_anthropic(cfg: Config) -> None:
    agent.init_anthropic_client(cfg.anthropic_api_key)
    if not agent.verify_anthropic_key():
        logger.critical("Anthropic API key verification failed. Exiting.")
        sys.exit(1)


def _verify_twitter(cfg: Config) -> None:
    twitter_client.init_client(
        consumer_key=cfg.twitter_api_key,
        consumer_secret=cfg.twitter_api_secret,
        access_token=cfg.twitter_access_token,
        access_token_secret=cfg.twitter_access_token_secret,
    )
    if not twitter_client.verify_credentials():
        logger.critical("Twitter credential verification failed. Exiting.")
        sys.exit(1)


def _verify_smtp(cfg: Config) -> None:
    if not email_sender.verify_smtp_connection(
        cfg.smtp_host, cfg.smtp_port, cfg.smtp_user, cfg.smtp_password
    ):
        logger.critical("SMTP connection verification failed. Exiting.")
        sys.exit(1)


# ---------------------------------------------------------------------------
# Webhook server thread
# ---------------------------------------------------------------------------


def _start_webhook_server(cfg: Config) -> None:
    """Start uvicorn in a daemon thread."""
    webhook_server.set_approval_secret(cfg.approval_secret)
    webhook_server.set_config(cfg)
    webhook_server.set_run_now_callback(lambda: scheduled_job())

    def _run() -> None:
        uvicorn.run(
            webhook_server.app,
            host=cfg.webhook_host,
            port=cfg.webhook_port,
            log_level="warning",
            access_log=False,
        )

    thread = threading.Thread(target=_run, daemon=True, name="webhook-server")
    thread.start()
    logger.info(
        "Webhook server started on %s:%d (public: %s)",
        cfg.webhook_host,
        cfg.webhook_port,
        cfg.webhook_public_url,
    )


# ---------------------------------------------------------------------------
# Banner
# ---------------------------------------------------------------------------


def _print_banner(cfg: Config, next_tweet_run: datetime, next_reply_run: datetime) -> None:
    border = "=" * 60
    print(border)
    print("  🐦  Twitter AI Posting Agent")
    print(border)
    print(f"  Tweet schedule  : every {cfg.post_schedule_hours} hour(s)")
    print(f"  Next tweet run  : {next_tweet_run.strftime('%Y-%m-%d %H:%M:%S UTC')}")
    print(f"  Reply schedule  : every {cfg.reply_interval_hours} hour(s)")
    print(f"  Next reply run  : {next_reply_run.strftime('%Y-%m-%d %H:%M:%S UTC')}")
    print(f"  Approval email  : {cfg.approval_email}")
    print(f"  Webhook URL     : {cfg.webhook_public_url}")
    print(f"  Dashboard       : {cfg.webhook_public_url}/")
    print(f"  Approval timeout: {cfg.approval_timeout_hours}h")
    print(f"  Brand voice     : {cfg.brand_voice_file}")
    print(f"  API call limit  : {cfg.api_calls_daily_limit}/day")
    print(f"  Anthropic key   : {cfg.masked(cfg.anthropic_api_key)}")
    print(f"  Twitter key     : {cfg.masked(cfg.twitter_api_key)}")
    print(border)
    print("  Press Ctrl+C to stop.")
    print(border)


# ---------------------------------------------------------------------------
# Signal handling
# ---------------------------------------------------------------------------

_shutdown_event = threading.Event()


def _handle_signal(signum: int, frame: object) -> None:  # noqa: ARG001
    logger.info("Received signal %d — shutting down gracefully.", signum)
    _shutdown_event.set()


# ---------------------------------------------------------------------------
# Public API for app.py launcher
# ---------------------------------------------------------------------------


def start_agent(cfg: Config) -> BackgroundScheduler:
    """
    Non-blocking setup + scheduler start for use by the desktop launcher (app.py).

    Returns the BackgroundScheduler so the caller can query next_run_time.
    """
    global _config, _scheduler

    _config = cfg

    _verify_brand_voice(cfg)
    database.create_tables()
    seed_default_account(cfg)
    _verify_anthropic(cfg)
    _verify_twitter(cfg)
    _verify_smtp(cfg)

    _start_webhook_server(cfg)
    time.sleep(0.5)

    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(
        scheduled_job,
        IntervalTrigger(hours=cfg.post_schedule_hours),
        id="tweet_job",
        replace_existing=True,
    )
    scheduler.add_job(
        reply_scheduled_job,
        IntervalTrigger(hours=cfg.reply_interval_hours),
        id="reply_job",
        replace_existing=True,
    )
    scheduler.start()
    _scheduler = scheduler

    logger.info("Agent started (non-blocking). Tweet + reply schedulers running.")
    return scheduler


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    global _config, _scheduler

    # 1. Load and validate config
    try:
        cfg = Config()
        _config = cfg
    except EnvironmentError as exc:
        print(f"[FATAL] Configuration error:\n{exc}", file=sys.stderr)
        sys.exit(1)

    # 2. Verify brand voice file exists
    _verify_brand_voice(cfg)

    # 3. Create database tables + seed default account
    try:
        database.create_tables()
    except Exception as exc:
        logger.critical("Database initialisation failed: %s", exc)
        sys.exit(1)
    seed_default_account(cfg)

    # 4–6. Verify external services
    _verify_anthropic(cfg)
    _verify_twitter(cfg)
    _verify_smtp(cfg)

    # 7. Start webhook server
    _start_webhook_server(cfg)
    time.sleep(1.0)

    # 8. Configure APScheduler
    scheduler = BackgroundScheduler(timezone="UTC")
    tweet_job = scheduler.add_job(
        scheduled_job,
        IntervalTrigger(hours=cfg.post_schedule_hours),
        id="tweet_job",
        replace_existing=True,
    )
    reply_job = scheduler.add_job(
        reply_scheduled_job,
        IntervalTrigger(hours=cfg.reply_interval_hours),
        id="reply_job",
        replace_existing=True,
    )
    scheduler.start()
    _scheduler = scheduler

    next_tweet_run: datetime = tweet_job.next_run_time  # type: ignore[assignment]
    next_reply_run: datetime = reply_job.next_run_time  # type: ignore[assignment]

    # 9. Print banner
    _print_banner(cfg, next_tweet_run, next_reply_run)

    # 10. Register signal handlers
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    # Run one tweet cycle immediately on startup
    logger.info("Running initial tweet generation cycle on startup...")
    scheduled_job()

    # Wait for shutdown signal
    _shutdown_event.wait()

    logger.info("Stopping scheduler...")
    scheduler.shutdown(wait=False)
    logger.info("Twitter Agent stopped.")


if __name__ == "__main__":
    main()
