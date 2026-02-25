"""
reply_runner.py — Per-cycle reply generation logic for monitored accounts.

Import chain (no circular deps):
  main → webhook_server → dashboard → reply_runner  ✓
  main → reply_runner                                ✓
  reply_runner never imports main or webhook_server
"""

import logging
from datetime import datetime, timezone, timedelta

import agent
import database
import email_sender
import token_manager
from config import Config
from twitter_client import TwitterClient

logger = logging.getLogger(__name__)


def run_reply_cycle(cfg: Config, posting_account: dict) -> int:
    """
    Check monitored accounts for new tweets and draft replies.

    Args:
        cfg: Agent configuration.
        posting_account: The `accounts` table row dict to post replies with.

    Returns:
        Number of reply drafts created this cycle.
    """
    posting_account_id: int | None = posting_account.get("id")
    posting_account_name: str = posting_account.get("name", "Default")

    # 1. Hard check: daily API call limit
    try:
        calls_today = database.get_api_calls_today()
    except Exception as exc:
        logger.error("Failed to read API usage count: %s", exc)
        return 0

    if calls_today >= cfg.api_calls_daily_limit:
        logger.warning(
            "Daily API call limit reached (%d/%d) — skipping reply cycle.",
            calls_today, cfg.api_calls_daily_limit,
        )
        return 0

    # 2. Get the next N accounts to check (rotation by last_checked_at)
    try:
        accounts_to_check = database.get_next_accounts_to_check(cfg.accounts_per_check)
    except Exception as exc:
        logger.error("Failed to fetch accounts to check: %s", exc)
        return 0

    if not accounts_to_check:
        logger.info("No active monitored accounts to check.")
        return 0

    logger.info(
        "=== Reply cycle starting for posting account: %s | checking %d monitored account(s) ===",
        posting_account_name, len(accounts_to_check),
    )

    total_drafted = 0
    cutoff_time = datetime.now(timezone.utc) - timedelta(hours=cfg.reply_search_hours)

    # Build a single TwitterClient using the posting account's credentials
    client = TwitterClient(
        consumer_key=posting_account["twitter_api_key"],
        consumer_secret=posting_account["twitter_api_secret"],
        access_token=posting_account["twitter_access_token"],
        access_token_secret=posting_account["twitter_access_token_secret"],
    )

    for monitored in accounts_to_check:
        if total_drafted >= cfg.replies_per_cycle:
            logger.info("Reply cap reached (%d) — stopping early.", cfg.replies_per_cycle)
            break

        handle = monitored["twitter_handle"]
        monitored_id = monitored["id"]
        attitude = monitored.get("attitude_slider", 5)

        # 3a. Resolve / cache the Twitter user ID
        user_id = monitored.get("twitter_user_id")
        if not user_id:
            logger.info("Looking up user_id for @%s...", handle)
            try:
                user_info = client.get_user_by_username(handle)
                database.log_api_call("get_user", account_checked=handle, success=bool(user_info))
            except Exception as exc:
                logger.error("Failed to look up @%s: %s", handle, exc)
                database.log_api_call("get_user", account_checked=handle, success=False)
                _mark_checked(monitored_id, monitored.get("last_tweet_id"))
                continue

            if not user_info:
                logger.warning("@%s not found on Twitter — skipping.", handle)
                _mark_checked(monitored_id, monitored.get("last_tweet_id"))
                continue

            user_id = user_info["id"]
            try:
                database.update_monitored_account_user_id(monitored_id, user_id)
            except Exception as exc:
                logger.warning("Could not cache user_id for @%s: %s", handle, exc)

        # 3b. Fetch timeline
        since_id = monitored.get("last_tweet_id") or None
        try:
            tweets = client.get_user_timeline(user_id, since_id=since_id, max_results=10)
            database.log_api_call("get_users_tweets", account_checked=handle, success=True)
        except Exception as exc:
            logger.error("Failed to fetch timeline for @%s: %s", handle, exc)
            database.log_api_call("get_users_tweets", account_checked=handle, success=False)
            _mark_checked(monitored_id, monitored.get("last_tweet_id"))
            continue

        if not tweets:
            logger.info("@%s: no new tweets since last check.", handle)
            _mark_checked(monitored_id, monitored.get("last_tweet_id"))
            continue

        # Track the newest tweet ID we see (for next cycle's cursor)
        newest_tweet_id = tweets[0]["id"]

        # 3c. Filter and draft replies
        for tweet in tweets:
            if total_drafted >= cfg.replies_per_cycle:
                break

            tweet_id = tweet["id"]
            tweet_text = tweet["text"]
            tweet_created_at = tweet.get("created_at")

            # Age filter
            if tweet_created_at is not None:
                # created_at may be timezone-aware or naive
                if tweet_created_at.tzinfo is None:
                    tweet_created_at = tweet_created_at.replace(tzinfo=timezone.utc)
                if tweet_created_at < cutoff_time:
                    logger.debug(
                        "@%s tweet %s is too old (%s) — skipping.",
                        handle, tweet_id, tweet_created_at,
                    )
                    continue

            # Dedup: skip if we already have a reply to this tweet
            try:
                if database.has_replied_to_tweet(tweet_id):
                    logger.debug("Already replied to tweet_id=%s — skipping.", tweet_id)
                    continue
            except Exception as exc:
                logger.warning("Dedup check failed for tweet_id=%s: %s", tweet_id, exc)

            # Don't reply to our own tweets (if the monitored handle matches posting account name)
            # We can't easily cross-reference without another API call, so we just log
            logger.info(
                "Drafting reply to @%s tweet_id=%s (attitude=%d): %.60s...",
                handle, tweet_id, attitude, tweet_text,
            )

            # Fetch recent replies for deduplication in the prompt
            try:
                recent_replies = database.get_recent_replies(limit=10, account_id=posting_account_id)
            except Exception as exc:
                logger.warning("Could not fetch recent replies: %s", exc)
                recent_replies = []

            # Generate reply via Claude
            try:
                reply_text = agent.generate_reply(
                    brand_voice_file=cfg.brand_voice_file,
                    original_tweet=tweet_text,
                    original_author=handle,
                    attitude_slider=attitude,
                    recent_replies=recent_replies,
                    max_length=cfg.max_tweet_length,
                )
            except Exception as exc:
                logger.error("Reply generation failed for tweet_id=%s: %s", tweet_id, exc)
                continue

            # Insert draft + generate real HMAC token
            try:
                tweet_db_id = database.insert_draft(
                    text=reply_text,
                    token="pending",
                    account_id=posting_account_id,
                    type="reply",
                    reply_to_tweet_id=tweet_id,
                    reply_to_author=handle,
                    attitude_slider=attitude,
                )
                real_token = token_manager.generate_token(tweet_db_id, cfg.approval_secret)
                database.update_status(tweet_db_id, "pending")
                database.update_approval_token(tweet_db_id, real_token)
            except Exception as exc:
                logger.error("Failed to save reply draft: %s", exc)
                continue

            logger.info(
                "Reply draft saved (id=%d, %d chars): %.80s...",
                tweet_db_id, len(reply_text), reply_text,
            )

            # Send approval email
            try:
                sent = email_sender.send_reply_approval_email(
                    tweet_text=reply_text,
                    tweet_db_id=tweet_db_id,
                    token=real_token,
                    webhook_public_url=cfg.webhook_public_url,
                    smtp_host=cfg.smtp_host,
                    smtp_port=cfg.smtp_port,
                    smtp_user=cfg.smtp_user,
                    smtp_password=cfg.smtp_password,
                    approval_email=cfg.approval_email,
                    timeout_hours=cfg.approval_timeout_hours,
                    subject_prefix=f"[{posting_account_name}] ",
                    original_tweet_text=tweet_text,
                    original_author=handle,
                    original_tweet_id=tweet_id,
                    attitude_slider=attitude,
                )
                if sent:
                    logger.info(
                        "Reply approval email sent for draft id=%d (@%s).",
                        tweet_db_id, handle,
                    )
                    total_drafted += 1
                else:
                    logger.error(
                        "Failed to send reply approval email for draft id=%d.", tweet_db_id
                    )
            except Exception as exc:
                logger.error("Exception sending reply approval email: %s", exc)

        # 3e. Update cursor for this monitored account
        _mark_checked(monitored_id, newest_tweet_id)

    logger.info(
        "=== Reply cycle complete for %s: %d draft(s) created ===",
        posting_account_name, total_drafted,
    )
    return total_drafted


def _mark_checked(monitored_id: int, last_tweet_id: str | None) -> None:
    """Update last_checked_at (and optionally last_tweet_id) for a monitored account."""
    try:
        if last_tweet_id:
            database.update_monitored_account_checked(monitored_id, last_tweet_id)
        else:
            # No tweet ID to set; just touch last_checked_at by passing a placeholder
            database.update_monitored_account_checked(monitored_id, "")
    except Exception as exc:
        logger.warning("Could not update last_checked for monitored id=%d: %s", monitored_id, exc)
