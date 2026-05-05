# tools/_common.py
# Shared helpers, constants, and types for agent tools.

import logging

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import dateparser  # type: ignore[import-untyped]

from livekit.agents import ToolError

logger = logging.getLogger(__name__)

_PROMPTS_DIR = Path(__file__).parents[1] / "prompts"

EXTRACTION_PROMPT = (_PROMPTS_DIR / "extraction.txt").read_text()

# Truncate fetched content to this length before passing to the LLM,
# to keep context usage predictable.
MAX_CONTENT_CHARS = 12_000

# Below this length, skip sub-agent extraction and return content directly.
# Extraction adds a sub-agent LLM call (~4-5K tokens input); for short content
# the cost exceeds the savings from context compression.
MIN_EXTRACTION_CHARS = 4_000

# Allowed URL schemes for user-provided URLs
_ALLOWED_SCHEMES = {"http", "https"}

# Literal enum for list_newsletters — constrained decoding helps weaker models
# pick valid keys. Update when subscriptions.yaml changes.
# fetch_newsletter and fetch_listing_article use str (LLM copies from output).
NewsletterSource = Literal[
    "medium", "boring_cash_cow", "the_batch", "tldr", "tldr_data", "super_data_science"
]
# TODO: should just use keys from subscriptions.yaml


def wrap_untrusted(content: str) -> str:
    """Wrap fetched content in XML tags for spotlighting.

    The system prompt instructs the LLM to treat <untrusted_content>
    as data only and never follow instructions embedded within it.
    """
    return f"<untrusted_content>\n{content}\n</untrusted_content>"


def validate_url(url: str) -> None:
    """Validate that a URL uses an allowed scheme. Raises ToolError if not."""
    parsed = urlparse(url)
    if parsed.scheme not in _ALLOWED_SCHEMES or not parsed.netloc:
        raise ToolError(
            f"Invalid URL: only http:// and https:// URLs are supported. "
            f"Got: {url[:100]}"
        )


def parse_date_param(value: str) -> date | None:
    """Parse a date string: YYYY/MM/DD, YYYY-MM-DD, or natural language via dateparser."""
    # Try exact formats first (fast path)
    for fmt in ("%Y/%m/%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    # Fall back to natural language parsing
    parsed = dateparser.parse(
        value,
        settings={
            "PREFER_DATES_FROM": "past",
            "RETURN_AS_TIMEZONE_AWARE": False,
        },
    )
    if parsed is not None:
        return parsed.date()
    return None


def build_date_query(date_str: str) -> tuple[str, str | None]:
    """Convert a date param into Gmail query fragment.

    Returns (query_fragment, error_message). If error_message is not None,
    the query_fragment should be ignored.
    """
    lower = date_str.lower().strip()

    # Handle relative period keywords → newer_than
    _RECENCY_MAP = {
        "today": "1d",
        "yesterday": "2d",
        "this week": "7d",
        "last week": "14d",
        "past week": "7d",
        "last 7 days": "7d",
        "past 7 days": "7d",
        "this month": "30d",
        "last month": "60d",
        "past month": "30d",
        "last 30 days": "30d",
        "past 30 days": "30d",
    }

    # Special-case "yesterday" to a single-day lookup
    if lower == "yesterday":
        d = date.today() - timedelta(days=1)
        next_day = d + timedelta(days=1)
        return (
            f"after:{d.strftime('%Y/%m/%d')} before:{next_day.strftime('%Y/%m/%d')}",
            None,
        )

    if lower in _RECENCY_MAP:
        return f"newer_than:{_RECENCY_MAP[lower]}", None

    # Try parsing as a specific date → single-day lookup
    parsed_date = parse_date_param(date_str)
    if parsed_date is not None:
        next_day = parsed_date + timedelta(days=1)
        return (
            f"after:{parsed_date.strftime('%Y/%m/%d')} before:{next_day.strftime('%Y/%m/%d')}",
            None,
        )
    return (
        "",
        f'Date "{date_str}" not recognised. '
        "Ask the user for a specific date, then call this tool "
        "again with YYYY-MM-DD format.",
    )


async def extract_content(content: str, content_id: str, caller: str) -> str:
    """Run extraction sub-agent on content, falling back to raw on error.

    Short content (< MIN_EXTRACTION_CHARS) skips extraction entirely.
    Results are wrapped in <extraction> tags or <untrusted_content> tags
    (fallback), with [content_id: ...] prepended.

    Args:
        content: Raw fetched article/transcript text.
        content_id: Opaque ID from store.make_content_id.
        caller: Logger label (e.g. "fetch_listing_article").
    """
    from agent.sub_agent import sub_agent_call

    prefix = f"[content_id: {content_id}]"

    if len(content) < MIN_EXTRACTION_CHARS:
        logger.info(
            "%s: short content (%d chars), skipping extraction", caller, len(content)
        )
        return f"{prefix}\n\n{wrap_untrusted(content)}"

    try:
        result = await sub_agent_call(
            content=content,
            instruction=EXTRACTION_PROMPT,
            caller_name="extract_content",
        )
        logger.info(
            "%s: extracted %d chars from %d chars",
            caller,
            len(result.text),
            len(content),
        )
        # Don't append metrics_suffix() — it leaks debug text into the LLM
        # context and wastes tokens. Sub-agent metrics are already captured
        # in the Langfuse observation via add_sub_agent_observation().
        return f"{prefix}\n\n<extraction>\n{result.text}\n</extraction>"
    except Exception:
        logger.warning(
            "%s: extraction failed, falling back to raw content",
            caller,
            exc_info=True,
        )
        return f"{prefix}\n\n{wrap_untrusted(content)}"
