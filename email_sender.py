"""
email_sender.py — HTML approval email sender using smtplib.
"""

import smtplib
import logging
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# HTML template for approval emails
# ---------------------------------------------------------------------------

_EMAIL_HTML_TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Tweet Draft for Approval</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      background: #f4f6f9;
      margin: 0;
      padding: 20px;
      color: #1a1a2e;
    }}
    .container {{
      max-width: 600px;
      margin: 0 auto;
      background: #ffffff;
      border-radius: 12px;
      box-shadow: 0 4px 20px rgba(0,0,0,0.1);
      overflow: hidden;
    }}
    .header {{
      background: linear-gradient(135deg, #1da1f2 0%, #0d8ecf 100%);
      padding: 28px 32px;
      color: white;
    }}
    .header h1 {{
      margin: 0;
      font-size: 22px;
      font-weight: 700;
      letter-spacing: -0.3px;
    }}
    .header p {{
      margin: 6px 0 0;
      opacity: 0.85;
      font-size: 14px;
    }}
    .body {{
      padding: 32px;
    }}
    .tweet-box {{
      background: #f8fafc;
      border: 2px solid #e2e8f0;
      border-radius: 10px;
      padding: 20px 24px;
      font-size: 17px;
      line-height: 1.6;
      color: #0f172a;
      margin-bottom: 20px;
      white-space: pre-wrap;
      word-break: break-word;
    }}
    .meta {{
      display: flex;
      gap: 20px;
      font-size: 13px;
      color: #64748b;
      margin-bottom: 28px;
    }}
    .meta span {{
      display: flex;
      align-items: center;
      gap: 4px;
    }}
    .buttons {{
      display: flex;
      gap: 16px;
      flex-wrap: wrap;
    }}
    .btn {{
      display: inline-block;
      padding: 14px 32px;
      border-radius: 8px;
      font-size: 16px;
      font-weight: 700;
      text-decoration: none;
      letter-spacing: 0.2px;
      text-align: center;
      min-width: 160px;
      box-sizing: border-box;
    }}
    .btn-approve {{
      background: #16a34a;
      color: #ffffff;
    }}
    .btn-reject {{
      background: #dc2626;
      color: #ffffff;
    }}
    .footer {{
      padding: 20px 32px;
      background: #f8fafc;
      border-top: 1px solid #e2e8f0;
      font-size: 12px;
      color: #94a3b8;
      text-align: center;
    }}
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <h1>🐦 Tweet Draft for Approval</h1>
      <p>Review and approve or reject this draft before it posts to X.</p>
    </div>
    <div class="body">
      <div class="tweet-box">{tweet_text}</div>
      <div class="meta">
        <span>📏 {char_count} / 280 characters</span>
        <span>🕐 Generated at {timestamp}</span>
      </div>
      <div class="buttons">
        <a class="btn btn-approve" href="{approve_url}">✅ APPROVE &amp; POST</a>
        <a class="btn btn-reject" href="{reject_url}">❌ REJECT</a>
      </div>
    </div>
    <div class="footer">
      This link expires after {timeout_hours} hours. Powered by Twitter Agent.
    </div>
  </div>
</body>
</html>
"""


def send_approval_email(
    tweet_text: str,
    tweet_db_id: int,
    token: str,
    webhook_public_url: str,
    smtp_host: str,
    smtp_port: int,
    smtp_user: str,
    smtp_password: str,
    approval_email: str,
    timeout_hours: int = 6,
    subject_prefix: str = "",
) -> bool:
    """
    Send an HTML approval email with APPROVE and REJECT buttons.

    Args:
        tweet_text: The drafted tweet content.
        tweet_db_id: The database ID of the draft (used in webhook URLs).
        token: The HMAC approval token.
        webhook_public_url: The base URL for the webhook server.
        smtp_host: SMTP server hostname.
        smtp_port: SMTP server port (587 for TLS).
        smtp_user: SMTP authentication username (sender email).
        smtp_password: SMTP authentication password (App Password).
        approval_email: Recipient email address.
        timeout_hours: Hours until the approval link expires (display only).
        subject_prefix: Optional prefix for the email subject (e.g. "[AccountName] ").

    Returns:
        True if the email was sent successfully, False otherwise.
    """
    approve_url = f"{webhook_public_url}/approve/{token}/{tweet_db_id}"
    reject_url = f"{webhook_public_url}/reject/{token}/{tweet_db_id}"
    char_count = len(tweet_text)
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    html_body = _EMAIL_HTML_TEMPLATE.format(
        tweet_text=_escape_html(tweet_text),
        char_count=char_count,
        timestamp=timestamp,
        approve_url=approve_url,
        reject_url=reject_url,
        timeout_hours=timeout_hours,
    )

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"{subject_prefix}🐦 Tweet Draft for Approval"
    msg["From"] = smtp_user
    msg["To"] = approval_email

    plain_text = (
        f"Tweet Draft for Approval\n\n"
        f"{tweet_text}\n\n"
        f"Characters: {char_count}/280\n"
        f"Generated: {timestamp}\n\n"
        f"APPROVE: {approve_url}\n"
        f"REJECT:  {reject_url}\n\n"
        f"This link expires in {timeout_hours} hours."
    )

    msg.attach(MIMEText(plain_text, "plain"))
    msg.attach(MIMEText(html_body, "html"))

    try:
        logger.info("Connecting to SMTP %s:%d to send approval email.", smtp_host, smtp_port)
        with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
            server.ehlo()
            server.starttls()
            server.login(smtp_user, smtp_password)
            server.sendmail(smtp_user, approval_email, msg.as_string())
        logger.info(
            "Approval email sent to %s for tweet_db_id=%d", approval_email, tweet_db_id
        )
        return True
    except smtplib.SMTPAuthenticationError as exc:
        logger.error(
            "SMTP authentication failed — check smtp_user and smtp_password: %s", exc
        )
        return False
    except smtplib.SMTPException as exc:
        logger.error("SMTP error sending approval email: %s", exc)
        return False
    except OSError as exc:
        logger.error("Network error connecting to SMTP server %s:%d: %s", smtp_host, smtp_port, exc)
        return False


def verify_smtp_connection(
    smtp_host: str, smtp_port: int, smtp_user: str, smtp_password: str
) -> bool:
    """
    Verify SMTP credentials by connecting, authenticating, and disconnecting.

    Returns:
        True if the connection and authentication succeed, False otherwise.
    """
    try:
        logger.info("Verifying SMTP connection to %s:%d...", smtp_host, smtp_port)
        with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.login(smtp_user, smtp_password)
        logger.info("SMTP connection verified successfully.")
        return True
    except smtplib.SMTPAuthenticationError as exc:
        logger.error("SMTP authentication failed: %s", exc)
        return False
    except Exception as exc:
        logger.error("SMTP connection verification failed: %s", exc)
        return False


def _escape_html(text: str) -> str:
    """Minimal HTML escaping for safe rendering in email body."""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


# ---------------------------------------------------------------------------
# Reply approval email
# ---------------------------------------------------------------------------

_REPLY_EMAIL_HTML_TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Reply Draft for Approval</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      background: #f4f6f9;
      margin: 0;
      padding: 20px;
      color: #1a1a2e;
    }}
    .container {{
      max-width: 600px;
      margin: 0 auto;
      background: #ffffff;
      border-radius: 12px;
      box-shadow: 0 4px 20px rgba(0,0,0,0.1);
      overflow: hidden;
    }}
    .header {{
      background: linear-gradient(135deg, #7c3aed 0%, #4f46e5 100%);
      padding: 28px 32px;
      color: white;
    }}
    .header h1 {{ margin: 0; font-size: 20px; font-weight: 700; }}
    .header p {{ margin: 6px 0 0; opacity: 0.85; font-size: 14px; }}
    .body {{ padding: 32px; }}
    .section-label {{
      font-size: 11px;
      font-weight: 700;
      color: #94a3b8;
      text-transform: uppercase;
      letter-spacing: 0.6px;
      margin-bottom: 8px;
    }}
    .original-tweet {{
      border-left: 4px solid #e2e8f0;
      padding: 12px 16px;
      margin-bottom: 24px;
      background: #f8fafc;
      border-radius: 0 8px 8px 0;
    }}
    .original-tweet .author {{
      font-size: 13px;
      font-weight: 700;
      color: #0f172a;
      margin-bottom: 6px;
    }}
    .original-tweet .text {{
      font-size: 15px;
      line-height: 1.5;
      color: #334155;
      white-space: pre-wrap;
      word-break: break-word;
    }}
    .original-tweet .link {{
      display: block;
      margin-top: 8px;
      font-size: 12px;
      color: #3b82f6;
      text-decoration: none;
    }}
    .attitude-row {{
      display: flex;
      align-items: center;
      gap: 10px;
      margin-bottom: 20px;
      font-size: 14px;
      color: #475569;
    }}
    .attitude-badge {{
      background: #fef3c7;
      color: #92400e;
      border-radius: 999px;
      padding: 3px 12px;
      font-size: 13px;
      font-weight: 700;
    }}
    .reply-box {{
      background: #f8fafc;
      border: 2px solid #e2e8f0;
      border-radius: 10px;
      padding: 20px 24px;
      font-size: 17px;
      line-height: 1.6;
      color: #0f172a;
      margin-bottom: 20px;
      white-space: pre-wrap;
      word-break: break-word;
    }}
    .meta {{
      font-size: 13px;
      color: #64748b;
      margin-bottom: 28px;
    }}
    .buttons {{ display: flex; gap: 16px; flex-wrap: wrap; }}
    .btn {{
      display: inline-block;
      padding: 14px 32px;
      border-radius: 8px;
      font-size: 16px;
      font-weight: 700;
      text-decoration: none;
      min-width: 160px;
      box-sizing: border-box;
      text-align: center;
    }}
    .btn-approve {{ background: #16a34a; color: #ffffff; }}
    .btn-reject  {{ background: #dc2626; color: #ffffff; }}
    .footer {{
      padding: 20px 32px;
      background: #f8fafc;
      border-top: 1px solid #e2e8f0;
      font-size: 12px;
      color: #94a3b8;
      text-align: center;
    }}
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <h1>↩️ Reply Draft for Approval</h1>
      <p>Replying to @{target_handle} — review before it posts</p>
    </div>
    <div class="body">
      <div class="section-label">Original Tweet by @{target_handle}</div>
      <div class="original-tweet">
        <div class="author">@{target_handle}</div>
        <div class="text">{original_tweet_text}</div>
        {tweet_link_html}
      </div>

      <div class="attitude-row">
        <span class="attitude-badge">Attitude {attitude_slider}/10</span>
        <span>{peppers}</span>
        <span style="color:#94a3b8">{attitude_label}</span>
      </div>

      <div class="section-label">Your Draft Reply</div>
      <div class="reply-box">{reply_text}</div>

      <div class="meta">
        📏 {char_count} / 280 characters &nbsp;·&nbsp; 🕐 Generated at {timestamp}
      </div>
      <div class="buttons">
        <a class="btn btn-approve" href="{approve_url}">✅ APPROVE &amp; REPLY</a>
        <a class="btn btn-reject"  href="{reject_url}">❌ REJECT</a>
      </div>
    </div>
    <div class="footer">
      This link expires after {timeout_hours} hours. Powered by Twitter Agent.
    </div>
  </div>
</body>
</html>
"""

_ATTITUDE_LABELS = {
    (1, 2):   "Super agreeable — enthusiastic and supportive",
    (3, 4):   "Friendly with your own angle",
    (5, 6):   "Balanced — conversational, may push back gently",
    (7, 8):   "Spicy — confident contrarian energy",
    (9, 10):  "Dry & exasperated — sharp but never mean",
}


def _attitude_label(slider: int) -> str:
    for (lo, hi), label in _ATTITUDE_LABELS.items():
        if lo <= slider <= hi:
            return label
    return ""


def _peppers(slider: int) -> str:
    """Return 🌶️ emojis proportional to the attitude level."""
    count = max(1, round(slider / 2))
    return "🌶️" * count


def send_reply_approval_email(
    tweet_text: str,
    tweet_db_id: int,
    token: str,
    webhook_public_url: str,
    smtp_host: str,
    smtp_port: int,
    smtp_user: str,
    smtp_password: str,
    approval_email: str,
    timeout_hours: int = 6,
    subject_prefix: str = "",
    original_tweet_text: str = "",
    original_author: str = "",
    original_tweet_id: str = "",
    attitude_slider: int = 5,
) -> bool:
    """
    Send an HTML approval email for a reply draft.

    Shows the original tweet in a quote block, the attitude level, and the
    draft reply, with APPROVE/REJECT buttons.

    Returns:
        True if the email was sent successfully, False otherwise.
    """
    approve_url = f"{webhook_public_url}/approve/{token}/{tweet_db_id}"
    reject_url = f"{webhook_public_url}/reject/{token}/{tweet_db_id}"
    char_count = len(tweet_text)
    timestamp = __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc
    ).strftime("%Y-%m-%d %H:%M UTC")

    handle = original_author.lstrip("@") if original_author else "unknown"

    if original_tweet_id:
        tweet_link_html = (
            f'<a class="link" href="https://twitter.com/{handle}/status/{original_tweet_id}">'
            f'View original tweet →</a>'
        )
    else:
        tweet_link_html = ""

    html_body = _REPLY_EMAIL_HTML_TEMPLATE.format(
        target_handle=_escape_html(handle),
        original_tweet_text=_escape_html(original_tweet_text),
        tweet_link_html=tweet_link_html,
        attitude_slider=attitude_slider,
        peppers=_peppers(attitude_slider),
        attitude_label=_escape_html(_attitude_label(attitude_slider)),
        reply_text=_escape_html(tweet_text),
        char_count=char_count,
        timestamp=timestamp,
        approve_url=approve_url,
        reject_url=reject_url,
        timeout_hours=timeout_hours,
    )

    plain_text = (
        f"Reply Draft for Approval → @{handle}\n\n"
        f"ORIGINAL TWEET by @{handle}:\n{original_tweet_text}\n\n"
        f"ATTITUDE: {attitude_slider}/10 — {_attitude_label(attitude_slider)}\n\n"
        f"YOUR DRAFT REPLY:\n{tweet_text}\n\n"
        f"Characters: {char_count}/280\n"
        f"Generated: {timestamp}\n\n"
        f"APPROVE: {approve_url}\n"
        f"REJECT:  {reject_url}\n\n"
        f"This link expires in {timeout_hours} hours."
    )

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"{subject_prefix}↩️ Reply Draft for Approval — @{handle}"
    msg["From"] = smtp_user
    msg["To"] = approval_email

    msg.attach(MIMEText(plain_text, "plain"))
    msg.attach(MIMEText(html_body, "html"))

    try:
        logger.info(
            "Connecting to SMTP %s:%d to send reply approval email.",
            smtp_host, smtp_port,
        )
        with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
            server.ehlo()
            server.starttls()
            server.login(smtp_user, smtp_password)
            server.sendmail(smtp_user, approval_email, msg.as_string())
        logger.info(
            "Reply approval email sent to %s for tweet_db_id=%d (@%s)",
            approval_email, tweet_db_id, handle,
        )
        return True
    except smtplib.SMTPAuthenticationError as exc:
        logger.error("SMTP authentication failed: %s", exc)
        return False
    except smtplib.SMTPException as exc:
        logger.error("SMTP error sending reply approval email: %s", exc)
        return False
    except OSError as exc:
        logger.error(
            "Network error connecting to SMTP server %s:%d: %s", smtp_host, smtp_port, exc
        )
        return False
