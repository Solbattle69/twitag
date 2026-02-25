"""
database.py — SQLite persistence layer for tweet drafts and their lifecycle states.
"""

import sqlite3
import logging
from contextlib import contextmanager
from typing import Generator, Optional

logger = logging.getLogger(__name__)

DB_PATH = "tweets.db"

VALID_STATUSES = ("pending", "approved", "rejected", "posted", "expired", "failed")


@contextmanager
def _get_conn() -> Generator[sqlite3.Connection, None, None]:
    """Thread-safe SQLite connection context manager."""
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _safe_alter(conn: sqlite3.Connection, sql: str) -> None:
    """Execute an ALTER TABLE statement, silently ignoring duplicate-column errors."""
    try:
        conn.execute(sql)
    except sqlite3.OperationalError:
        pass  # Column already exists


def create_tables() -> None:
    """Create all tables and apply safe schema migrations."""
    accounts_sql = """
    CREATE TABLE IF NOT EXISTS accounts (
        id                          INTEGER PRIMARY KEY AUTOINCREMENT,
        name                        TEXT NOT NULL UNIQUE,
        twitter_api_key             TEXT NOT NULL,
        twitter_api_secret          TEXT NOT NULL,
        twitter_access_token        TEXT NOT NULL,
        twitter_access_token_secret TEXT NOT NULL,
        active                      INTEGER NOT NULL DEFAULT 1,
        created_at                  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """
    tweets_sql = """
    CREATE TABLE IF NOT EXISTS tweets (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        draft_text       TEXT    NOT NULL,
        status           TEXT    NOT NULL CHECK(status IN ('pending','approved','rejected','posted','expired','failed')),
        tweet_id         TEXT,
        approval_token   TEXT,
        created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        resolved_at      TIMESTAMP,
        posted_at        TIMESTAMP,
        error_message    TEXT
    );
    """
    monitored_accounts_sql = """
    CREATE TABLE IF NOT EXISTS monitored_accounts (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        twitter_handle   TEXT NOT NULL UNIQUE,
        twitter_user_id  TEXT,
        attitude_slider  INTEGER DEFAULT 5 CHECK(attitude_slider BETWEEN 1 AND 10),
        is_active        BOOLEAN DEFAULT 1,
        last_checked_at  TIMESTAMP,
        last_tweet_id    TEXT,
        created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """
    api_usage_log_sql = """
    CREATE TABLE IF NOT EXISTS api_usage_log (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        endpoint         TEXT NOT NULL,
        account_checked  TEXT,
        called_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        success          BOOLEAN DEFAULT 1
    );
    """
    try:
        with _get_conn() as conn:
            conn.execute(accounts_sql)
            conn.execute(tweets_sql)
            conn.execute(monitored_accounts_sql)
            conn.execute(api_usage_log_sql)
            # Safe migrations — existing columns are silently skipped
            _safe_alter(conn, "ALTER TABLE tweets ADD COLUMN account_id INTEGER REFERENCES accounts(id);")
            _safe_alter(conn, "ALTER TABLE tweets ADD COLUMN type TEXT DEFAULT 'tweet';")
            _safe_alter(conn, "ALTER TABLE tweets ADD COLUMN reply_to_tweet_id TEXT;")
            _safe_alter(conn, "ALTER TABLE tweets ADD COLUMN reply_to_author TEXT;")
            _safe_alter(conn, "ALTER TABLE tweets ADD COLUMN attitude_slider INTEGER;")
        logger.info("Database tables ensured at %s", DB_PATH)
    except Exception as exc:
        logger.error("Failed to create database tables: %s", exc)
        raise


# ---------------------------------------------------------------------------
# Posting account functions
# ---------------------------------------------------------------------------


def insert_account(
    name: str,
    twitter_api_key: str,
    twitter_api_secret: str,
    twitter_access_token: str,
    twitter_access_token_secret: str,
) -> int:
    sql = """
    INSERT INTO accounts (name, twitter_api_key, twitter_api_secret, twitter_access_token, twitter_access_token_secret)
    VALUES (?, ?, ?, ?, ?);
    """
    try:
        with _get_conn() as conn:
            cursor = conn.execute(
                sql,
                (name, twitter_api_key, twitter_api_secret, twitter_access_token, twitter_access_token_secret),
            )
            row_id: int = cursor.lastrowid  # type: ignore[assignment]
            logger.info("Inserted account id=%d name=%s", row_id, name)
            return row_id
    except Exception as exc:
        logger.error("Failed to insert account: %s", exc)
        raise


def get_accounts() -> list[dict]:
    sql = "SELECT * FROM accounts ORDER BY active DESC, created_at ASC;"
    try:
        with _get_conn() as conn:
            rows = conn.execute(sql).fetchall()
        return [dict(row) for row in rows]
    except Exception as exc:
        logger.error("Failed to fetch accounts: %s", exc)
        raise


def get_account_by_id(account_id: int) -> Optional[dict]:
    sql = "SELECT * FROM accounts WHERE id = ? LIMIT 1;"
    try:
        with _get_conn() as conn:
            row = conn.execute(sql, (account_id,)).fetchone()
        return dict(row) if row else None
    except Exception as exc:
        logger.error("Failed to fetch account id=%d: %s", account_id, exc)
        raise


def delete_account(account_id: int) -> None:
    sql = "DELETE FROM accounts WHERE id = ?;"
    try:
        with _get_conn() as conn:
            conn.execute(sql, (account_id,))
        logger.info("Deleted account id=%d", account_id)
    except Exception as exc:
        logger.error("Failed to delete account id=%d: %s", account_id, exc)
        raise


def toggle_account_active(account_id: int) -> None:
    sql = "UPDATE accounts SET active = CASE WHEN active = 1 THEN 0 ELSE 1 END WHERE id = ?;"
    try:
        with _get_conn() as conn:
            conn.execute(sql, (account_id,))
        logger.info("Toggled active for account id=%d", account_id)
    except Exception as exc:
        logger.error("Failed to toggle account id=%d: %s", account_id, exc)
        raise


# ---------------------------------------------------------------------------
# Monitored accounts functions
# ---------------------------------------------------------------------------


def insert_monitored_account(
    handle: str,
    user_id: Optional[str] = None,
    attitude: int = 5,
) -> int:
    """Insert a new monitored account. Returns new row ID."""
    # Strip leading @ if present
    handle = handle.lstrip("@")
    sql = """
    INSERT INTO monitored_accounts (twitter_handle, twitter_user_id, attitude_slider)
    VALUES (?, ?, ?);
    """
    try:
        with _get_conn() as conn:
            cursor = conn.execute(sql, (handle, user_id, attitude))
            row_id: int = cursor.lastrowid  # type: ignore[assignment]
            logger.info("Inserted monitored account id=%d handle=@%s", row_id, handle)
            return row_id
    except Exception as exc:
        logger.error("Failed to insert monitored account @%s: %s", handle, exc)
        raise


def get_monitored_accounts(active_only: bool = False) -> list[dict]:
    """Fetch monitored accounts, optionally only active ones."""
    if active_only:
        sql = "SELECT * FROM monitored_accounts WHERE is_active = 1 ORDER BY created_at ASC;"
    else:
        sql = "SELECT * FROM monitored_accounts ORDER BY is_active DESC, created_at ASC;"
    try:
        with _get_conn() as conn:
            rows = conn.execute(sql).fetchall()
        return [dict(row) for row in rows]
    except Exception as exc:
        logger.error("Failed to fetch monitored accounts: %s", exc)
        raise


def get_monitored_account_by_id(account_id: int) -> Optional[dict]:
    """Fetch a single monitored account by ID."""
    sql = "SELECT * FROM monitored_accounts WHERE id = ? LIMIT 1;"
    try:
        with _get_conn() as conn:
            row = conn.execute(sql, (account_id,)).fetchone()
        return dict(row) if row else None
    except Exception as exc:
        logger.error("Failed to fetch monitored account id=%d: %s", account_id, exc)
        raise


def get_next_accounts_to_check(limit: int = 5) -> list[dict]:
    """
    Return the next N active monitored accounts to check, ordered by
    last_checked_at ASC NULLS FIRST — ensuring rotation across all accounts.
    """
    sql = """
    SELECT * FROM monitored_accounts
    WHERE is_active = 1
    ORDER BY last_checked_at ASC NULLS FIRST
    LIMIT ?;
    """
    try:
        with _get_conn() as conn:
            rows = conn.execute(sql, (limit,)).fetchall()
        return [dict(row) for row in rows]
    except Exception as exc:
        logger.error("Failed to fetch next accounts to check: %s", exc)
        raise


def update_monitored_account_checked(account_id: int, last_tweet_id: str) -> None:
    """Update last_checked_at and last_tweet_id after a successful timeline fetch."""
    sql = """
    UPDATE monitored_accounts
    SET last_checked_at = CURRENT_TIMESTAMP, last_tweet_id = ?
    WHERE id = ?;
    """
    try:
        with _get_conn() as conn:
            conn.execute(sql, (last_tweet_id, account_id))
        logger.debug("Updated last_checked for monitored account id=%d", account_id)
    except Exception as exc:
        logger.error("Failed to update checked timestamp for id=%d: %s", account_id, exc)
        raise


def update_monitored_account_user_id(account_id: int, user_id: str) -> None:
    """Cache the resolved Twitter user ID for a monitored account."""
    sql = "UPDATE monitored_accounts SET twitter_user_id = ? WHERE id = ?;"
    try:
        with _get_conn() as conn:
            conn.execute(sql, (user_id, account_id))
        logger.debug("Cached twitter_user_id=%s for monitored account id=%d", user_id, account_id)
    except Exception as exc:
        logger.error("Failed to cache user_id for monitored account id=%d: %s", account_id, exc)
        raise


def update_monitored_account_attitude(account_id: int, attitude: int) -> None:
    """Update the attitude slider (1–10) for a monitored account."""
    if not 1 <= attitude <= 10:
        raise ValueError(f"Attitude must be between 1 and 10, got {attitude}")
    sql = "UPDATE monitored_accounts SET attitude_slider = ? WHERE id = ?;"
    try:
        with _get_conn() as conn:
            conn.execute(sql, (attitude, account_id))
        logger.info("Updated attitude_slider=%d for monitored account id=%d", attitude, account_id)
    except Exception as exc:
        logger.error("Failed to update attitude for monitored account id=%d: %s", account_id, exc)
        raise


def delete_monitored_account(account_id: int) -> None:
    """Delete a monitored account by ID."""
    sql = "DELETE FROM monitored_accounts WHERE id = ?;"
    try:
        with _get_conn() as conn:
            conn.execute(sql, (account_id,))
        logger.info("Deleted monitored account id=%d", account_id)
    except Exception as exc:
        logger.error("Failed to delete monitored account id=%d: %s", account_id, exc)
        raise


def toggle_monitored_account(account_id: int) -> None:
    """Toggle the is_active flag of a monitored account."""
    sql = "UPDATE monitored_accounts SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END WHERE id = ?;"
    try:
        with _get_conn() as conn:
            conn.execute(sql, (account_id,))
        logger.info("Toggled is_active for monitored account id=%d", account_id)
    except Exception as exc:
        logger.error("Failed to toggle monitored account id=%d: %s", account_id, exc)
        raise


# ---------------------------------------------------------------------------
# API usage log functions
# ---------------------------------------------------------------------------


def log_api_call(
    endpoint: str,
    account_checked: Optional[str] = None,
    success: bool = True,
) -> None:
    """Log a Twitter API call for rate limit tracking."""
    sql = "INSERT INTO api_usage_log (endpoint, account_checked, success) VALUES (?, ?, ?);"
    try:
        with _get_conn() as conn:
            conn.execute(sql, (endpoint, account_checked, 1 if success else 0))
    except Exception as exc:
        logger.error("Failed to log API call: %s", exc)
        raise


def get_api_calls_today() -> int:
    """Return the number of API calls logged today (UTC)."""
    sql = "SELECT COUNT(*) FROM api_usage_log WHERE date(called_at) = date('now');"
    try:
        with _get_conn() as conn:
            row = conn.execute(sql).fetchone()
        return row[0] if row else 0
    except Exception as exc:
        logger.error("Failed to count today's API calls: %s", exc)
        raise


def get_api_calls_this_month() -> int:
    """Return the number of API calls logged this calendar month (UTC)."""
    sql = """
    SELECT COUNT(*) FROM api_usage_log
    WHERE strftime('%Y-%m', called_at) = strftime('%Y-%m', 'now');
    """
    try:
        with _get_conn() as conn:
            row = conn.execute(sql).fetchone()
        return row[0] if row else 0
    except Exception as exc:
        logger.error("Failed to count this month's API calls: %s", exc)
        raise


def get_api_usage_stats() -> dict:
    """Return {today, this_month} API call counts."""
    return {
        "today": get_api_calls_today(),
        "this_month": get_api_calls_this_month(),
    }


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------


def get_stats() -> dict:
    """
    Return aggregate stats for the dashboard.

    Returns:
        Dict with keys: posted, pending, rejected, expired, failed,
        accounts_active, replies_posted, replies_pending.
    """
    tweets_sql = """
    SELECT
        SUM(CASE WHEN status = 'posted'   AND (type IS NULL OR type = 'tweet') THEN 1 ELSE 0 END) AS posted,
        SUM(CASE WHEN status = 'pending'  AND (type IS NULL OR type = 'tweet') THEN 1 ELSE 0 END) AS pending,
        SUM(CASE WHEN status = 'rejected' THEN 1 ELSE 0 END) AS rejected,
        SUM(CASE WHEN status = 'expired'  THEN 1 ELSE 0 END) AS expired,
        SUM(CASE WHEN status = 'failed'   THEN 1 ELSE 0 END) AS failed,
        SUM(CASE WHEN status = 'posted'   AND type = 'reply' THEN 1 ELSE 0 END) AS replies_posted,
        SUM(CASE WHEN status = 'pending'  AND type = 'reply' THEN 1 ELSE 0 END) AS replies_pending
    FROM tweets;
    """
    accounts_sql = "SELECT COUNT(*) AS accounts_active FROM accounts WHERE active = 1;"
    try:
        with _get_conn() as conn:
            t = dict(conn.execute(tweets_sql).fetchone())
            a = dict(conn.execute(accounts_sql).fetchone())
        return {
            "posted":          t.get("posted") or 0,
            "pending":         t.get("pending") or 0,
            "rejected":        t.get("rejected") or 0,
            "expired":         t.get("expired") or 0,
            "failed":          t.get("failed") or 0,
            "accounts_active": a.get("accounts_active") or 0,
            "replies_posted":  t.get("replies_posted") or 0,
            "replies_pending": t.get("replies_pending") or 0,
        }
    except Exception as exc:
        logger.error("Failed to fetch stats: %s", exc)
        raise


# ---------------------------------------------------------------------------
# Approval token
# ---------------------------------------------------------------------------


def update_approval_token(tweet_db_id: int, token: str) -> None:
    """Directly update the approval_token column for a tweet row."""
    sql = "UPDATE tweets SET approval_token = ? WHERE id = ?;"
    try:
        with _get_conn() as conn:
            conn.execute(sql, (token, tweet_db_id))
        logger.debug("Updated approval_token for tweet id=%d", tweet_db_id)
    except Exception as exc:
        logger.error("Failed to update approval_token for tweet id=%d: %s", tweet_db_id, exc)
        raise


# ---------------------------------------------------------------------------
# Tweet CRUD
# ---------------------------------------------------------------------------


def insert_draft(
    text: str,
    token: str,
    account_id: Optional[int] = None,
    type: str = "tweet",
    reply_to_tweet_id: Optional[str] = None,
    reply_to_author: Optional[str] = None,
    attitude_slider: Optional[int] = None,
) -> int:
    """
    Insert a new draft tweet with status 'pending'.

    Args:
        text: The generated tweet/reply text.
        token: The HMAC approval token (placeholder or real).
        account_id: Optional posting account ID.
        type: 'tweet' or 'reply'.
        reply_to_tweet_id: Tweet ID being replied to (for replies).
        reply_to_author: @handle of the tweet being replied to.
        attitude_slider: Attitude level used (for replies).

    Returns:
        The auto-incremented row ID of the new record.
    """
    sql = """
    INSERT INTO tweets
        (draft_text, status, approval_token, account_id, type, reply_to_tweet_id, reply_to_author, attitude_slider)
    VALUES (?, 'pending', ?, ?, ?, ?, ?, ?);
    """
    try:
        with _get_conn() as conn:
            cursor = conn.execute(
                sql, (text, token, account_id, type, reply_to_tweet_id, reply_to_author, attitude_slider)
            )
            row_id: int = cursor.lastrowid  # type: ignore[assignment]
            logger.info(
                "Inserted %s draft id=%d (%.40s...)", type, row_id, text
            )
            return row_id
    except Exception as exc:
        logger.error("Failed to insert draft: %s", exc)
        raise


def update_status(tweet_db_id: int, status: str, **kwargs: object) -> None:
    """
    Update the status of a tweet record and optionally set additional columns.

    Supported kwargs: tweet_id, resolved_at, posted_at, error_message
    """
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{status}'. Must be one of {VALID_STATUSES}")

    allowed_columns = {"tweet_id", "resolved_at", "posted_at", "error_message"}
    extra_cols = {k: v for k, v in kwargs.items() if k in allowed_columns}

    set_clauses = ["status = ?"]
    params: list[object] = [status]

    for col, val in extra_cols.items():
        set_clauses.append(f"{col} = ?")
        params.append(val)

    params.append(tweet_db_id)
    sql = f"UPDATE tweets SET {', '.join(set_clauses)} WHERE id = ?;"

    try:
        with _get_conn() as conn:
            conn.execute(sql, params)
        logger.info("Updated tweet id=%d to status='%s'", tweet_db_id, status)
    except Exception as exc:
        logger.error("Failed to update tweet id=%d: %s", tweet_db_id, exc)
        raise


def get_recent_tweets(limit: int = 20, account_id: Optional[int] = None) -> list[dict]:
    """
    Fetch the most recent posted tweets (not replies) for deduplication context.

    Args:
        limit: Maximum number of records to return.
        account_id: If given, filter to this account only.
    """
    if account_id is not None:
        sql = """
        SELECT id, draft_text, tweet_id, posted_at
        FROM tweets
        WHERE status = 'posted' AND (type IS NULL OR type = 'tweet') AND account_id = ?
        ORDER BY posted_at DESC
        LIMIT ?;
        """
        params: tuple = (account_id, limit)
    else:
        sql = """
        SELECT id, draft_text, tweet_id, posted_at
        FROM tweets
        WHERE status = 'posted' AND (type IS NULL OR type = 'tweet')
        ORDER BY posted_at DESC
        LIMIT ?;
        """
        params = (limit,)
    try:
        with _get_conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    except Exception as exc:
        logger.error("Failed to fetch recent tweets: %s", exc)
        raise


def get_recent_replies(limit: int = 10, account_id: Optional[int] = None) -> list[dict]:
    """Fetch recent posted replies for deduplication context in reply generation."""
    if account_id is not None:
        sql = """
        SELECT id, draft_text, reply_to_author, posted_at
        FROM tweets
        WHERE status = 'posted' AND type = 'reply' AND account_id = ?
        ORDER BY posted_at DESC
        LIMIT ?;
        """
        params: tuple = (account_id, limit)
    else:
        sql = """
        SELECT id, draft_text, reply_to_author, posted_at
        FROM tweets
        WHERE status = 'posted' AND type = 'reply'
        ORDER BY posted_at DESC
        LIMIT ?;
        """
        params = (limit,)
    try:
        with _get_conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    except Exception as exc:
        logger.error("Failed to fetch recent replies: %s", exc)
        raise


def has_replied_to_tweet(reply_to_tweet_id: str) -> bool:
    """
    Check whether we already have a draft or posted reply to a given tweet ID.
    Prevents duplicate replies.
    """
    sql = """
    SELECT COUNT(*) FROM tweets
    WHERE reply_to_tweet_id = ?
      AND status NOT IN ('rejected', 'expired', 'failed');
    """
    try:
        with _get_conn() as conn:
            row = conn.execute(sql, (reply_to_tweet_id,)).fetchone()
        return (row[0] or 0) > 0
    except Exception as exc:
        logger.error("Failed to check replied_to for tweet_id=%s: %s", reply_to_tweet_id, exc)
        raise


def get_all_tweets(
    limit: int = 100,
    status_filter: Optional[str] = None,
    type_filter: Optional[str] = None,
) -> list[dict]:
    """
    Fetch tweet history with optional status and type filters.

    Args:
        limit: Maximum records to return.
        status_filter: e.g. 'posted', 'pending' — None for all statuses.
        type_filter: 'tweet' or 'reply' — None for all types.

    Returns:
        List of tweet dicts ordered by created_at DESC.
    """
    conditions: list[str] = []
    params: list[object] = []

    if status_filter:
        conditions.append("t.status = ?")
        params.append(status_filter)
    if type_filter:
        conditions.append("t.type = ?")
        params.append(type_filter)

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    params.append(limit)

    sql = f"""
    SELECT t.*, a.name as account_name
    FROM tweets t
    LEFT JOIN accounts a ON t.account_id = a.id
    {where_clause}
    ORDER BY t.created_at DESC
    LIMIT ?;
    """
    try:
        with _get_conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    except Exception as exc:
        logger.error("Failed to fetch tweet history: %s", exc)
        raise


def get_pending_by_token(token: str) -> Optional[dict]:
    """
    Look up a pending tweet by its approval token.

    Returns:
        A dict of the tweet row (including type, reply_to_tweet_id), or None if not found.
    """
    sql = """
    SELECT id, draft_text, status, approval_token, created_at,
           account_id, type, reply_to_tweet_id, reply_to_author, attitude_slider
    FROM tweets
    WHERE approval_token = ?
    LIMIT 1;
    """
    try:
        with _get_conn() as conn:
            row = conn.execute(sql, (token,)).fetchone()
        return dict(row) if row else None
    except Exception as exc:
        logger.error("Failed to look up pending tweet by token: %s", exc)
        raise


def expire_old_pending(timeout_hours: int, account_id: Optional[int] = None) -> int:
    """
    Mark pending tweets older than timeout_hours as 'expired'.

    Args:
        timeout_hours: How many hours before a pending draft expires.
        account_id: If given, only expire for this account.

    Returns:
        The number of rows updated.
    """
    if account_id is not None:
        sql = """
        UPDATE tweets
        SET status = 'expired', resolved_at = CURRENT_TIMESTAMP
        WHERE status = 'pending'
          AND account_id = ?
          AND created_at < datetime('now', ? || ' hours');
        """
        params: tuple = (account_id, f"-{timeout_hours}")
    else:
        sql = """
        UPDATE tweets
        SET status = 'expired', resolved_at = CURRENT_TIMESTAMP
        WHERE status = 'pending'
          AND created_at < datetime('now', ? || ' hours');
        """
        params = (f"-{timeout_hours}",)
    try:
        with _get_conn() as conn:
            cursor = conn.execute(sql, params)
            count: int = cursor.rowcount
        if count:
            logger.info("Expired %d old pending tweet(s) (timeout=%dh)", count, timeout_hours)
        return count
    except Exception as exc:
        logger.error("Failed to expire old pending tweets: %s", exc)
        raise
