# tools/articles.py
# User-provided content fetching tool (articles, podcasts, YouTube).

import asyncio
import logging

from textwrap import dedent

from knowledge import store
from knowledge.fetcher import fetch_and_cache
from knowledge.fetcher.orchestrator import normalize_url, source_key_for_url
from livekit.agents import RunContext, function_tool

from ._common import MAX_CONTENT_CHARS, validate_url, wrap_untrusted

logger = logging.getLogger(__name__)


@function_tool()
async def fetch_user_content(
    context: RunContext, url: str, bypass_truncation: bool = False
) -> str | None:
    """Fetch content from any URL the user provides — article, podcast, or YouTube video.

    Returns a truncated excerpt by default. Podcasts are transcribed via
    Groq Whisper; YouTube transcripts are pulled from captions.

    Args:
        url: Valid URL from user (article page, .mp3 audio, or YouTube link).
        bypass_truncation: Default False. True ONLY on explicit user request
            ("full article", "don't cut off").
    """
    logger.info("fetch_user_content: url=%s", url)
    validate_url(url)
    loop = asyncio.get_running_loop()

    # Check cache before firing generate_reply to avoid duplicate messages
    # when fetch_and_cache returns instantly from its internal cache.
    normalized = normalize_url(url)
    src_key = source_key_for_url(normalized)
    content_id = store.make_content_id(src_key, normalized)
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if not cached or not cached.content_md:
        cached = await loop.run_in_executor(
            None, lambda: store.get_content_by_url(normalized)
        )

    is_transcript = src_key in ("podcast", "youtube")

    if cached and cached.content_md:
        logger.info("fetch_user_content: cache hit for %s", content_id)
        content = cached.content_md
    else:
        if src_key == "podcast":
            context.session.say("Transcribing the podcast now. This may take a moment.")
        elif src_key == "youtube":
            context.session.say("Fetching the YouTube transcript now.")
        else:
            context.session.say("Fetching the article now.")

        task = asyncio.ensure_future(
            loop.run_in_executor(
                None,
                lambda: fetch_and_cache(url, content_origin="user"),
            )
        )

        await context.speech_handle.wait_if_not_interrupted([task])
        if context.speech_handle.interrupted:
            logger.info("fetch_user_content: interrupted by user")
            task.cancel()
            return None

        content = task.result()

    if not content:
        logger.warning("fetch_user_content: all tiers failed for %s", url)
        if src_key == "podcast":
            return f"Could not transcribe the podcast at {url}. The download or transcription failed."
        if src_key == "youtube":
            return f"Could not get the transcript for {url}. The video may have no captions available."
        return (
            f"Could not fetch the article at {url}. "
            "It may be paywalled, blocked by Cloudflare, or unavailable."
        )

    content_id_line = f"[content_id: {content_id}]"

    if bypass_truncation:
        logger.info("fetch_user_content: returning full %d chars", len(content))
        return f"{content_id_line}\n\n{wrap_untrusted(content)}"

    is_truncated = len(content) > MAX_CONTENT_CHARS
    truncated = content[:MAX_CONTENT_CHARS]
    logger.info(
        "fetch_user_content: returning %d/%d chars%s",
        len(truncated),
        len(content),
        " (truncated)" if is_truncated else "",
    )
    if is_truncated and is_transcript:
        prefix = dedent(
            f"""\
            {content_id_line}
            [Transcript ({MAX_CONTENT_CHARS:,} of {len(content):,} chars shown).
            Summarise the key points from this transcript for the user.
            Mention that the full transcript is available if they want to ask
            specific questions about it.]\n\n"""
        )
        return prefix + wrap_untrusted(truncated)
    if is_truncated:
        prefix = dedent(
            f"""\
            {content_id_line}
            [Partial Article Only ({MAX_CONTENT_CHARS:,} of {len(content):,} chars).
            DO NOT summarise yet. Tell the user the article was truncated and ask:
            should you summarise now, or fetch the full article then summarise?
            Wait for their answer.]\n\n"""
        )
        return prefix + wrap_untrusted(truncated)
    return f"{content_id_line}\n\n{wrap_untrusted(truncated)}"
