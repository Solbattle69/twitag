"""
job_runner.py — Extracted per-cycle tweet generation logic.

Avoids circular imports:
  main.py → webhook_server.py → dashboard.py → job_runner.py  ✓
  main.py → job_runner.py                                       ✓
"""

import logging

import agent
import database
import email_sender
import token_manager
from config import Config

logger = logging.getLogger(__name__)


def run_cycle(cfg: Config, account: dict) -> bool:
    """
    Run one tweet generation cycle for the given account.

    account dict keys:
        id (int | None)   — DB account ID (None for legacy/config-based)
        name (str)        — Display name for email subject
        twitter_api_key, twitter_api_secret,
        twitter_access_token, twitter_access_token_secret

    Returns:
        True if the cycle completed (email sent), False on any error.
    """
    account_id: int | None = account.get("id")
    account_name: str = account.get("name", "Default")

    logger.info("=== Cycle starting for account: %s ===", account_name)

    # 1. Expire stale pending drafts for this account
    try:
        expired = database.expire_old_pending(cfg.approval_timeout_hours, account_id)
        if expired:
            logger.info("[%s] Expired %d stale pending draft(s).", account_name, expired)
    except Exception as exc:
        logger.error("[%s] Error expiring old pending drafts: %s", account_name, exc)

    # 2. Fetch recent tweets for deduplication
    try:
        recent_tweets = database.get_recent_tweets(limit=20, account_id=account_id)
    except Exception as exc:
        logger.error("[%s] Failed to fetch recent tweets: %s", account_name, exc)
        return False

    # 3. Generate tweet via Claude
    try:
        draft_text = agent.generate_tweet(
            brand_voice_file=cfg.brand_voice_file,
            recent_tweets=recent_tweets,
            max_length=cfg.max_tweet_length,
        )
    except Exception as exc:
        logger.error("[%s] Tweet generation failed: %s", account_name, exc)
        return False

    # 4. Insert draft with placeholder token, then write real token
    try:
        tweet_db_id = database.insert_draft(draft_text, "pending", account_id)
        real_token = token_manager.generate_token(tweet_db_id, cfg.approval_secret)
        database.update_status(tweet_db_id, "pending")
        database.update_approval_token(tweet_db_id, real_token)
    except Exception as exc:
        logger.error("[%s] Failed to save draft to database: %s", account_name, exc)
        return False

    logger.info(
        "[%s] Draft saved to DB (id=%d, %d chars): %.80s...",
        account_name,
        tweet_db_id,
        len(draft_text),
        draft_text,
    )

    # 5. Send approval email with account name prefix
    try:
        sent = email_sender.send_approval_email(
            tweet_text=draft_text,
            tweet_db_id=tweet_db_id,
            token=real_token,
            webhook_public_url=cfg.webhook_public_url,
            smtp_host=cfg.smtp_host,
            smtp_port=cfg.smtp_port,
            smtp_user=cfg.smtp_user,
            smtp_password=cfg.smtp_password,
            approval_email=cfg.approval_email,
            timeout_hours=cfg.approval_timeout_hours,
            subject_prefix=f"[{account_name}] ",
        )
        if sent:
            logger.info("[%s] Approval email sent to %s.", account_name, cfg.approval_email)
        else:
            logger.error("[%s] Failed to send approval email for draft id=%d.", account_name, tweet_db_id)
            return False
    except Exception as exc:
        logger.error("[%s] Exception sending approval email: %s", account_name, exc)
        return False

    logger.info("=== Cycle complete for account: %s ===", account_name)
    return True
