"""
webhook_server.py — FastAPI webhook server for tweet approval and rejection.
"""

import logging
from datetime import datetime, timezone
from typing import Callable, Optional

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

import database
import token_manager
import twitter_client
from twitter_client import TwitterClient

logger = logging.getLogger(__name__)

app = FastAPI(title="Twitter Agent Webhook", docs_url=None, redoc_url=None)

# ---------------------------------------------------------------------------
# Shared state
# ---------------------------------------------------------------------------

_approval_secret: str = ""
_config = None  # Config | None — set by main.py
_run_now_callback: Optional[Callable] = None


def set_approval_secret(secret: str) -> None:
    """Store the approval secret for use in token validation."""
    global _approval_secret
    _approval_secret = secret


def set_config(cfg) -> None:
    """Store the config for use when no account_id is set (legacy path)."""
    global _config
    _config = cfg


def set_run_now_callback(fn: Callable) -> None:
    """Register a callback that triggers an immediate scheduled job run."""
    global _run_now_callback
    _run_now_callback = fn


def _get_secret() -> str:
    if not _approval_secret:
        raise RuntimeError("Approval secret not set. Call set_approval_secret() first.")
    return _approval_secret


# ---------------------------------------------------------------------------
# Include dashboard router (imported here to avoid circular at module level)
# ---------------------------------------------------------------------------


def _mount_dashboard() -> None:
    import dashboard
    app.include_router(dashboard.router)


_mount_dashboard()

# ---------------------------------------------------------------------------
# Shared HTML page builder
# ---------------------------------------------------------------------------

_PAGE_TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{title}</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      background: {bg_color};
      min-height: 100vh;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 20px;
    }}
    .card {{
      background: #ffffff;
      border-radius: 16px;
      box-shadow: 0 8px 32px rgba(0,0,0,0.12);
      padding: 48px 40px;
      max-width: 520px;
      width: 100%;
      text-align: center;
    }}
    .icon {{ font-size: 56px; margin-bottom: 20px; }}
    h1 {{
      font-size: 26px;
      font-weight: 700;
      color: #0f172a;
      margin-bottom: 12px;
    }}
    p {{
      font-size: 16px;
      color: #475569;
      line-height: 1.6;
      margin-bottom: 12px;
    }}
    .tweet-box {{
      background: #f1f5f9;
      border-radius: 10px;
      padding: 16px 20px;
      font-size: 16px;
      line-height: 1.6;
      color: #0f172a;
      text-align: left;
      margin: 20px 0;
      white-space: pre-wrap;
      word-break: break-word;
    }}
    .detail {{
      font-size: 13px;
      color: #94a3b8;
      margin-top: 4px;
    }}
    .error-box {{
      background: #fef2f2;
      border: 1px solid #fecaca;
      border-radius: 8px;
      padding: 12px 16px;
      font-size: 14px;
      color: #dc2626;
      text-align: left;
      margin-top: 16px;
      word-break: break-word;
    }}
  </style>
</head>
<body>
  <div class="card">
    <div class="icon">{icon}</div>
    <h1>{title}</h1>
    {body}
  </div>
</body>
</html>
"""


def _render_page(
    title: str,
    icon: str,
    body: str,
    bg_color: str = "#f0fdf4",
    status_code: int = 200,
) -> HTMLResponse:
    html = _PAGE_TEMPLATE.format(
        title=title, icon=icon, body=body, bg_color=bg_color
    )
    return HTMLResponse(content=html, status_code=status_code)


def _expired_page() -> HTMLResponse:
    body = "<p>This approval link has already been used, has expired, or is invalid.</p>"
    return _render_page(
        title="Link Expired or Already Used",
        icon="⚠️",
        body=body,
        bg_color="#fffbeb",
        status_code=410,
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/health")
def health_check() -> dict:
    """Health check endpoint."""
    return {"status": "ok"}


@app.get("/approve/{token}/{tweet_db_id}", response_class=HTMLResponse)
def approve(token: str, tweet_db_id: int) -> HTMLResponse:
    """
    Approve a pending tweet draft: validate token, post to X, update DB.
    Returns a user-friendly HTML page.
    """
    logger.info("Received APPROVE request for tweet_db_id=%d", tweet_db_id)

    # --- 1. Look up the record and validate token ---
    record = database.get_pending_by_token(token)

    if record is None:
        logger.warning("No record found for token (tweet_db_id=%d).", tweet_db_id)
        return _expired_page()

    if record["status"] != "pending":
        logger.warning(
            "Approve attempted on non-pending tweet id=%d (status=%s).",
            record["id"],
            record["status"],
        )
        return _expired_page()

    if not token_manager.validate_token(token, record["id"], _get_secret()):
        logger.warning("Invalid token for tweet_db_id=%d.", tweet_db_id)
        return _expired_page()

    # --- 2. Resolve which account to post with ---
    account_id = record.get("account_id")
    client: TwitterClient

    if account_id:
        account = database.get_account_by_id(account_id)
        if account is None:
            logger.error("Account id=%d not found for tweet id=%d.", account_id, record["id"])
            return _render_page(
                title="Account Not Found",
                icon="❌",
                body="<p>The Twitter account for this tweet could not be found.</p>",
                bg_color="#fef2f2",
                status_code=500,
            )
        client = TwitterClient(
            consumer_key=account["twitter_api_key"],
            consumer_secret=account["twitter_api_secret"],
            access_token=account["twitter_access_token"],
            access_token_secret=account["twitter_access_token_secret"],
        )
    else:
        # Legacy path: use the module-level default client
        client = twitter_client._get_default_client()  # type: ignore[attr-defined]

    # --- 3. Post to X (tweet or reply) ---
    draft_text: str = record["draft_text"]
    now_utc = datetime.now(timezone.utc).isoformat()
    record_type = record.get("type") or "tweet"

    try:
        if record_type == "reply":
            reply_to_id = record.get("reply_to_tweet_id")
            if not reply_to_id:
                raise ValueError("reply_to_tweet_id is missing from the tweet record.")
            tweet_id = client.reply_to_tweet(draft_text, reply_to_id)
        else:
            tweet_id = client.post_tweet(draft_text)
    except Exception as exc:
        error_msg = str(exc)
        logger.error("Failed to post tweet id=%d: %s", record["id"], error_msg)
        database.update_status(
            record["id"],
            "failed",
            resolved_at=now_utc,
            error_message=error_msg,
        )
        body = (
            f"<p>Your tweet was approved but could not be posted due to a Twitter API error.</p>"
            f'<div class="tweet-box">{_escape_html(draft_text)}</div>'
            f'<div class="error-box">Error: {_escape_html(error_msg)}</div>'
        )
        return _render_page(
            title="Posting Failed",
            icon="❌",
            body=body,
            bg_color="#fef2f2",
            status_code=500,
        )

    # --- 4. Update DB to posted ---
    database.update_status(
        record["id"],
        "posted",
        tweet_id=tweet_id,
        resolved_at=now_utc,
        posted_at=now_utc,
    )
    logger.info("Tweet id=%d posted successfully as tweet_id=%s.", record["id"], tweet_id)

    if record_type == "reply":
        reply_author = record.get("reply_to_author") or ""
        posted_label = f"Reply to @{reply_author} posted!" if reply_author else "Reply posted!"
        body = (
            f"<p>Your reply has been posted to X successfully!</p>"
            f'<div class="tweet-box">{_escape_html(draft_text)}</div>'
            f'<p class="detail">Tweet ID: {tweet_id}</p>'
            f'<p class="detail">Posted at: {now_utc[:19].replace("T", " ")} UTC</p>'
        )
        return _render_page(title=posted_label, icon="↩️", body=body, bg_color="#f0fdf4")
    else:
        body = (
            f"<p>Your tweet has been posted to X successfully!</p>"
            f'<div class="tweet-box">{_escape_html(draft_text)}</div>'
            f'<p class="detail">Tweet ID: {tweet_id}</p>'
            f'<p class="detail">Posted at: {now_utc[:19].replace("T", " ")} UTC</p>'
        )
        return _render_page(title="Tweet Posted!", icon="✅", body=body, bg_color="#f0fdf4")


@app.get("/reject/{token}/{tweet_db_id}", response_class=HTMLResponse)
def reject(token: str, tweet_db_id: int) -> HTMLResponse:
    """
    Reject a pending tweet draft: validate token, update DB to rejected.
    Returns a user-friendly HTML page.
    """
    logger.info("Received REJECT request for tweet_db_id=%d", tweet_db_id)

    record = database.get_pending_by_token(token)

    if record is None:
        logger.warning("No record found for token (tweet_db_id=%d).", tweet_db_id)
        return _expired_page()

    if record["status"] != "pending":
        logger.warning(
            "Reject attempted on non-pending tweet id=%d (status=%s).",
            record["id"],
            record["status"],
        )
        return _expired_page()

    if not token_manager.validate_token(token, record["id"], _get_secret()):
        logger.warning("Invalid token for tweet_db_id=%d.", tweet_db_id)
        return _expired_page()

    now_utc = datetime.now(timezone.utc).isoformat()
    database.update_status(record["id"], "rejected", resolved_at=now_utc)
    logger.info("Tweet id=%d rejected.", record["id"])

    draft_text: str = record["draft_text"]
    body = (
        f"<p>This tweet draft has been rejected and will not be posted.</p>"
        f'<div class="tweet-box">{_escape_html(draft_text)}</div>'
        f'<p class="detail">A new draft will be generated at the next scheduled interval.</p>'
    )
    return _render_page(
        title="Tweet Rejected",
        icon="🗑️",
        body=body,
        bg_color="#fef2f2",
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _escape_html(text: str) -> str:
    """Minimal HTML escaping."""
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )
