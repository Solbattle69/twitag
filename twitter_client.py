"""
twitter_client.py — Tweepy v2 API client for posting tweets and verifying credentials.
"""

import logging
import tweepy

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# TwitterClient class (per-account, used by webhook_server + dashboard)
# ---------------------------------------------------------------------------


class TwitterClient:
    """Per-account Tweepy v2 client wrapper."""

    def __init__(
        self,
        consumer_key: str,
        consumer_secret: str,
        access_token: str,
        access_token_secret: str,
    ) -> None:
        self._client = tweepy.Client(
            consumer_key=consumer_key,
            consumer_secret=consumer_secret,
            access_token=access_token,
            access_token_secret=access_token_secret,
        )

    def post_tweet(self, text: str) -> str:
        """
        Post a tweet using the Twitter v2 API.

        Returns:
            The tweet ID string returned by the API.

        Raises:
            tweepy.TweepyException: On API-level errors.
            RuntimeError: If the API returns no data.
        """
        try:
            logger.info("Posting tweet: %.60s...", text)
            response = self._client.create_tweet(text=text)
            if not response.data:
                raise RuntimeError("Twitter API returned no data after posting tweet.")
            tweet_id: str = str(response.data["id"])
            logger.info("Tweet posted successfully. tweet_id=%s", tweet_id)
            return tweet_id
        except tweepy.Forbidden as exc:
            logger.error("Twitter API 403 Forbidden — check Read+Write permissions: %s", exc)
            raise
        except tweepy.Unauthorized as exc:
            logger.error("Twitter API 401 Unauthorized — check API keys and tokens: %s", exc)
            raise
        except tweepy.TooManyRequests as exc:
            logger.error("Twitter API rate limit exceeded: %s", exc)
            raise
        except tweepy.TweepyException as exc:
            logger.error("Twitter API error: %s", exc)
            raise
        except Exception as exc:
            logger.error("Unexpected error posting tweet: %s", exc)
            raise

    def verify_credentials(self) -> bool:
        """
        Verify that the configured credentials are valid.

        Returns:
            True if credentials are valid, False otherwise.
        """
        try:
            response = self._client.get_me()
            if response.data:
                logger.info(
                    "Twitter credentials verified. Authenticated as: @%s (id=%s)",
                    response.data.username,
                    response.data.id,
                )
                return True
            logger.error("Twitter credentials check returned no data.")
            return False
        except tweepy.TweepyException as exc:
            logger.error("Twitter credential verification failed: %s", exc)
            return False
        except Exception as exc:
            logger.error("Unexpected error verifying Twitter credentials: %s", exc)
            return False

    def get_user_by_username(self, username: str) -> dict | None:
        """
        Look up a Twitter user by handle (without @).

        Returns:
            Dict with keys 'id', 'username', 'name', or None if not found.
        """
        username = username.lstrip("@")
        try:
            response = self._client.get_user(username=username)
            if response.data:
                return {
                    "id": str(response.data.id),
                    "username": response.data.username,
                    "name": response.data.name,
                }
            logger.warning("get_user_by_username: no data returned for @%s", username)
            return None
        except tweepy.TweepyException as exc:
            logger.error("Failed to look up user @%s: %s", username, exc)
            return None
        except Exception as exc:
            logger.error("Unexpected error looking up @%s: %s", username, exc)
            return None

    def get_user_timeline(
        self,
        user_id: str,
        since_id: str | None = None,
        max_results: int = 10,
    ) -> list[dict]:
        """
        Fetch recent original tweets from a user's timeline.

        Automatically excludes retweets and replies.
        Requests created_at for age filtering.

        Args:
            user_id: The Twitter user ID string.
            since_id: Only return tweets newer than this ID (pagination cursor).
            max_results: Number of tweets to fetch (5–100).

        Returns:
            List of dicts with keys: id (str), text (str), created_at (datetime | None).
        """
        # max_results must be between 5 and 100 per API spec
        max_results = max(5, min(100, max_results))
        try:
            response = self._client.get_users_tweets(
                id=user_id,
                since_id=since_id,
                tweet_fields=["created_at"],
                exclude=["retweets", "replies"],
                max_results=max_results,
            )
            if not response.data:
                return []
            results = []
            for tweet in response.data:
                results.append({
                    "id": str(tweet.id),
                    "text": tweet.text,
                    "created_at": getattr(tweet, "created_at", None),
                })
            logger.info(
                "Fetched %d tweets from user_id=%s (since_id=%s)",
                len(results), user_id, since_id,
            )
            return results
        except tweepy.TweepyException as exc:
            logger.error("Failed to fetch timeline for user_id=%s: %s", user_id, exc)
            raise
        except Exception as exc:
            logger.error("Unexpected error fetching timeline for user_id=%s: %s", user_id, exc)
            raise

    def reply_to_tweet(self, text: str, in_reply_to_tweet_id: str) -> str:
        """
        Post a reply to an existing tweet.

        Args:
            text: The reply text (≤280 characters).
            in_reply_to_tweet_id: The tweet ID to reply to.

        Returns:
            The new tweet ID string.

        Raises:
            tweepy.TweepyException: On API-level errors.
            RuntimeError: If the API returns no data.
        """
        try:
            logger.info(
                "Posting reply to tweet_id=%s: %.60s...", in_reply_to_tweet_id, text
            )
            response = self._client.create_tweet(
                text=text,
                in_reply_to_tweet_id=in_reply_to_tweet_id,
            )
            if not response.data:
                raise RuntimeError("Twitter API returned no data after posting reply.")
            tweet_id: str = str(response.data["id"])
            logger.info("Reply posted successfully. tweet_id=%s", tweet_id)
            return tweet_id
        except tweepy.Forbidden as exc:
            logger.error("Twitter API 403 Forbidden posting reply: %s", exc)
            raise
        except tweepy.Unauthorized as exc:
            logger.error("Twitter API 401 Unauthorized posting reply: %s", exc)
            raise
        except tweepy.TooManyRequests as exc:
            logger.error("Twitter API rate limit exceeded posting reply: %s", exc)
            raise
        except tweepy.TweepyException as exc:
            logger.error("Twitter API error posting reply: %s", exc)
            raise
        except Exception as exc:
            logger.error("Unexpected error posting reply: %s", exc)
            raise


# ---------------------------------------------------------------------------
# Module-level backward-compat API (used by main.py startup verification)
# ---------------------------------------------------------------------------

_default_client: TwitterClient | None = None


def init_client(
    consumer_key: str,
    consumer_secret: str,
    access_token: str,
    access_token_secret: str,
) -> None:
    """
    Initialise the module-level default TwitterClient with OAuth 1.0a credentials.

    Args:
        consumer_key: Twitter API Key (consumer key).
        consumer_secret: Twitter API Key Secret (consumer secret).
        access_token: OAuth access token.
        access_token_secret: OAuth access token secret.
    """
    global _default_client
    _default_client = TwitterClient(
        consumer_key=consumer_key,
        consumer_secret=consumer_secret,
        access_token=access_token,
        access_token_secret=access_token_secret,
    )
    logger.info("Twitter (tweepy v2) client initialised.")


def _get_default_client() -> TwitterClient:
    if _default_client is None:
        raise RuntimeError(
            "Twitter client has not been initialised. Call init_client() first."
        )
    return _default_client


def verify_credentials() -> bool:
    """Verify credentials using the default module-level client."""
    return _get_default_client().verify_credentials()


def post_tweet(text: str) -> str:
    """Post a tweet using the default module-level client."""
    return _get_default_client().post_tweet(text)
