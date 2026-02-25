"""
agent.py — Claude-powered tweet and reply generation with retry logic and deduplication.
"""

import time
import logging
from anthropic import Anthropic, APIError, APIConnectionError, APITimeoutError

logger = logging.getLogger(__name__)

_anthropic_client: Anthropic | None = None

MODEL = "claude-sonnet-4-20250514"
MAX_RETRIES = 3
INITIAL_BACKOFF = 2.0  # seconds

SYSTEM_PROMPT_TEMPLATE = """\
You are a social media manager. Write a single tweet (max 280 characters) that is engaging, on-brand, and original.

BRAND VOICE GUIDELINES:
{brand_voice}

RECENT TWEETS (do NOT repeat or closely paraphrase these):
{recent_tweets}

RULES:
- Output ONLY the tweet text, nothing else — no quotes, no labels, no explanation
- Stay under 280 characters strictly
- Be authentic and conversational, not corporate
- Include 1-2 relevant hashtags only if they feel natural
- Vary format: questions, statements, hot takes, tips, observations
- Never start with "Hey" or "Did you know"

Write one tweet now."""

REPLY_SYSTEM_PROMPT_TEMPLATE = """\
You are a social media manager replying to a tweet by @{handle}.

BRAND VOICE:
{brand_voice}

ATTITUDE LEVEL: {slider}/10
1-2  = Genuinely supportive, enthusiastic, adds value, agrees warmly — your biggest fan who is also smart
3-4  = Friendly with your own angle, warm agreement with a personal twist — cool coworker at happy hour
5-6  = Balanced, conversational, may offer a different perspective — thoughtful reply guy
7-8  = Confident, playful contrarianism, spicy hot takes — devil's advocate but still likeable
9-10 = Dry, mildly exasperated humor — sharp but NEVER mean or personal — founder who has seen this take 100 times

CRITICAL GUARDRAIL (applies at ALL levels, especially 9-10):
- NEVER be rude, insulting, or personal
- NEVER be toxic, troll-like, or flame-war energy
- Nothing that would embarrass the brand if screenshotted
- Never mean-spirited in any way

ORIGINAL TWEET by @{handle}:
{original_tweet}

RECENT REPLIES YOU'VE WRITTEN (do NOT repeat or closely paraphrase these):
{recent_replies}

RULES:
- Output ONLY the reply text — no labels, no quotes, no explanation
- Keep it concise — this is a reply, not a standalone tweet
- Under 280 characters strictly
- Feel like a real person wrote it, not a brand account
- Match attitude level {slider}/10 precisely

Write one reply now."""


def init_anthropic_client(api_key: str) -> None:
    """Initialise the module-level Anthropic client."""
    global _anthropic_client
    _anthropic_client = Anthropic(api_key=api_key)
    logger.info("Anthropic client initialised.")


def _get_anthropic_client() -> Anthropic:
    if _anthropic_client is None:
        raise RuntimeError(
            "Anthropic client has not been initialised. Call init_anthropic_client() first."
        )
    return _anthropic_client


def verify_anthropic_key() -> bool:
    """Verify the Anthropic API key works by making a minimal API call."""
    try:
        client = _get_anthropic_client()
        response = client.messages.create(
            model=MODEL,
            max_tokens=10,
            messages=[{"role": "user", "content": "Say OK."}],
        )
        logger.info(
            "Anthropic API key verified. Model response: %s",
            response.content[0].text.strip(),
        )
        return True
    except Exception as exc:
        logger.error("Anthropic API key verification failed: %s", exc)
        return False


def _load_brand_voice(filepath: str) -> str:
    """
    Read brand voice guidelines from disk.

    Raises:
        FileNotFoundError: If the file does not exist at the given path.
    """
    try:
        with open(filepath, "r", encoding="utf-8") as fh:
            content = fh.read().strip()
        logger.debug("Loaded brand voice from %s (%d chars)", filepath, len(content))
        return content
    except FileNotFoundError:
        raise FileNotFoundError(
            f"Brand voice file not found: '{filepath}'. "
            f"Set BRAND_VOICE_FILE in .env to a valid path."
        )
    except OSError as exc:
        raise OSError(f"Could not read brand voice file '{filepath}': {exc}") from exc


def _format_recent_tweets(recent: list[dict]) -> str:
    """Format recent posted tweets for deduplication context in the prompt."""
    if not recent:
        return "(No previous tweets yet — this is the first one.)"
    lines = []
    for i, row in enumerate(recent, 1):
        text = row.get("draft_text", "")
        lines.append(f"{i}. {text}")
    return "\n".join(lines)


def _format_recent_replies(recent: list[dict]) -> str:
    """Format recent posted replies for deduplication context."""
    if not recent:
        return "(No previous replies yet.)"
    lines = []
    for i, row in enumerate(recent, 1):
        author = row.get("reply_to_author", "")
        text = row.get("draft_text", "")
        prefix = f"→ @{author}: " if author else ""
        lines.append(f"{i}. {prefix}{text}")
    return "\n".join(lines)


def generate_tweet(
    brand_voice_file: str,
    recent_tweets: list[dict],
    max_length: int = 280,
) -> str:
    """
    Generate a tweet using Claude with exponential-backoff retries.

    Args:
        brand_voice_file: Path to brand voice file.
        recent_tweets: List of recent posted tweet dicts (from database.get_recent_tweets).
        max_length: Maximum allowed tweet character count.

    Returns:
        The generated tweet text (validated ≤ max_length characters).

    Raises:
        RuntimeError: If all retries are exhausted without a valid tweet.
        FileNotFoundError: If the brand voice file does not exist.
    """
    client = _get_anthropic_client()
    brand_voice = _load_brand_voice(brand_voice_file)
    recent_str = _format_recent_tweets(recent_tweets)

    system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
        brand_voice=brand_voice,
        recent_tweets=recent_str,
    )

    last_error: Exception | None = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            logger.info("Calling Claude API for tweet generation (attempt %d/%d)", attempt, MAX_RETRIES)
            response = client.messages.create(
                model=MODEL,
                max_tokens=300,
                system=system_prompt,
                messages=[{"role": "user", "content": "Write one tweet now."}],
            )

            raw_text: str = response.content[0].text.strip()
            logger.debug("Claude raw response: %s", raw_text)

            if (raw_text.startswith('"') and raw_text.endswith('"')) or (
                raw_text.startswith("'") and raw_text.endswith("'")
            ):
                raw_text = raw_text[1:-1].strip()

            if len(raw_text) > max_length:
                logger.warning(
                    "Generated tweet is %d chars (max %d) — retrying (attempt %d/%d).",
                    len(raw_text), max_length, attempt, MAX_RETRIES,
                )
                last_error = ValueError(f"Tweet too long: {len(raw_text)} chars (max {max_length}).")
                continue

            logger.info(
                "Tweet generated successfully (%d chars): %.80s...",
                len(raw_text), raw_text,
            )
            return raw_text

        except (APIError, APIConnectionError, APITimeoutError) as exc:
            last_error = exc
            backoff = INITIAL_BACKOFF * (2 ** (attempt - 1))
            logger.error(
                "Anthropic API error on attempt %d/%d: %s. Retrying in %.1fs.",
                attempt, MAX_RETRIES, exc, backoff,
            )
            if attempt < MAX_RETRIES:
                time.sleep(backoff)

        except Exception as exc:
            last_error = exc
            logger.error("Unexpected error generating tweet: %s", exc)
            raise

    raise RuntimeError(
        f"Failed to generate a valid tweet after {MAX_RETRIES} attempts. "
        f"Last error: {last_error}"
    )


def generate_reply(
    brand_voice_file: str,
    original_tweet: str,
    original_author: str,
    attitude_slider: int,
    recent_replies: list[dict],
    max_length: int = 280,
) -> str:
    """
    Generate a reply to a tweet using Claude, calibrated to the attitude slider.

    Args:
        brand_voice_file: Path to brand voice file.
        original_tweet: Text of the tweet being replied to.
        original_author: Twitter handle of the tweet's author (without @).
        attitude_slider: Integer 1–10 controlling tone (1=agreeable, 10=dry/sharp).
        recent_replies: Recent posted replies for deduplication context.
        max_length: Maximum reply length in characters.

    Returns:
        The generated reply text (validated ≤ max_length characters).

    Raises:
        RuntimeError: If all retries are exhausted.
        FileNotFoundError: If the brand voice file does not exist.
    """
    client = _get_anthropic_client()
    brand_voice = _load_brand_voice(brand_voice_file)
    recent_str = _format_recent_replies(recent_replies)
    handle = original_author.lstrip("@")

    system_prompt = REPLY_SYSTEM_PROMPT_TEMPLATE.format(
        handle=handle,
        brand_voice=brand_voice,
        slider=attitude_slider,
        original_tweet=original_tweet,
        recent_replies=recent_str,
    )

    last_error: Exception | None = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            logger.info(
                "Calling Claude API for reply generation (attempt %d/%d, attitude=%d)",
                attempt, MAX_RETRIES, attitude_slider,
            )
            response = client.messages.create(
                model=MODEL,
                max_tokens=300,
                system=system_prompt,
                messages=[{"role": "user", "content": "Write one reply now."}],
            )

            raw_text: str = response.content[0].text.strip()
            logger.debug("Claude raw reply response: %s", raw_text)

            if (raw_text.startswith('"') and raw_text.endswith('"')) or (
                raw_text.startswith("'") and raw_text.endswith("'")
            ):
                raw_text = raw_text[1:-1].strip()

            if len(raw_text) > max_length:
                logger.warning(
                    "Generated reply is %d chars (max %d) — retrying (attempt %d/%d).",
                    len(raw_text), max_length, attempt, MAX_RETRIES,
                )
                last_error = ValueError(f"Reply too long: {len(raw_text)} chars (max {max_length}).")
                continue

            logger.info(
                "Reply generated successfully (%d chars, attitude=%d): %.80s...",
                len(raw_text), attitude_slider, raw_text,
            )
            return raw_text

        except (APIError, APIConnectionError, APITimeoutError) as exc:
            last_error = exc
            backoff = INITIAL_BACKOFF * (2 ** (attempt - 1))
            logger.error(
                "Anthropic API error on attempt %d/%d: %s. Retrying in %.1fs.",
                attempt, MAX_RETRIES, exc, backoff,
            )
            if attempt < MAX_RETRIES:
                time.sleep(backoff)

        except Exception as exc:
            last_error = exc
            logger.error("Unexpected error generating reply: %s", exc)
            raise

    raise RuntimeError(
        f"Failed to generate a valid reply after {MAX_RETRIES} attempts. "
        f"Last error: {last_error}"
    )
