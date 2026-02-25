"""
token_manager.py — HMAC-SHA256 token generation and validation for approval links.
"""

import hmac
import hashlib
import logging

logger = logging.getLogger(__name__)


def generate_token(tweet_id: int, secret: str) -> str:
    """
    Generate an HMAC-SHA256 token for a given tweet_id and secret.

    Args:
        tweet_id: The database row ID of the draft tweet.
        secret: The APPROVAL_SECRET from config.

    Returns:
        A hex-encoded HMAC-SHA256 digest string.
    """
    message = f"{secret}:{tweet_id}".encode("utf-8")
    token = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    logger.debug("Generated token for tweet_id=%d", tweet_id)
    return token


def validate_token(token: str, tweet_id: int, secret: str) -> bool:
    """
    Validate a token using constant-time comparison to prevent timing attacks.

    Args:
        token: The token from the URL to validate.
        tweet_id: The database row ID of the draft tweet.
        secret: The APPROVAL_SECRET from config.

    Returns:
        True if the token is valid, False otherwise.
    """
    expected = generate_token(tweet_id, secret)
    is_valid = hmac.compare_digest(expected, token)
    if not is_valid:
        logger.warning("Token validation failed for tweet_id=%d", tweet_id)
    return is_valid
