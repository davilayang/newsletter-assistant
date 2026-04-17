# tools/articles.py
# User-provided content fetching tool (articles, podcasts, YouTube).

import asyncio
import logging

from knowledge import store
from knowledge.fetcher import fetch_and_cache
from knowledge.fetcher.orchestrator import normalize_url, source_key_for_url
from livekit.agents import RunContext, function_tool

from agent.sub_agent import EXTRACTION_PROMPT, sub_agent_call

from ._common import (
    MAX_CONTENT_CHARS,
    MIN_EXTRACTION_CHARS,
    validate_url,
    wrap_untrusted,
)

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

    # Short content: return directly, extraction cost exceeds savings.
    if len(content) < MIN_EXTRACTION_CHARS:
        logger.info(
            "fetch_user_content: short content (%d chars), skipping extraction",
            len(content),
        )
        return f"{content_id_line}\n\n{wrap_untrusted(content)}"

    # Extract key information via sub-agent — raw content never enters main context.
    source_content = content if bypass_truncation else content[:MAX_CONTENT_CHARS]
    try:
        extraction = await sub_agent_call(
            content=source_content,
            instruction=EXTRACTION_PROMPT,
        )
        logger.info(
            "fetch_user_content: extracted %d chars from %d chars",
            len(extraction),
            len(source_content),
        )
        return f"{content_id_line}\n\n<extraction>\n{extraction}\n</extraction>"
    except Exception:
        logger.warning(
            "fetch_user_content: extraction failed, falling back to raw content",
            exc_info=True,
        )
        truncated = content[:MAX_CONTENT_CHARS]
        return f"{content_id_line}\n\n{wrap_untrusted(truncated)}"


@function_tool()
async def ask_about_article(context: RunContext, content_id: str, question: str) -> str:
    """Ask a specific question about a previously fetched article.

    Use this when the user wants details beyond what the initial extraction
    provided — exact quotes, specific sections, or deep-dive questions.
    The full article is loaded from the database and answered by a
    specialist sub-agent.

    Args:
        content_id: Copy verbatim from the "[content_id: ...]" line at the
            start of the most recent fetch output.
        question: The user's specific question about the article.
    """
    logger.info("ask_about_article: content_id=%s question=%r", content_id, question)
    loop = asyncio.get_running_loop()
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if not cached or not cached.content_md:
        logger.warning("ask_about_article: content not found — %s", content_id)
        return (
            f"Content not found for {content_id}. "
            "The article may not have been fetched yet."
        )

    instruction = (
        "Answer the following question about this article. "
        "Be specific and cite relevant parts from the text.\n\n"
        f"Question: {question}"
    )
    try:
        answer = await sub_agent_call(
            content=cached.content_md,
            instruction=instruction,
        )
    except Exception:
        logger.warning("ask_about_article: sub-agent failed", exc_info=True)
        return "Sorry, I couldn't process that question right now. Please try again."
    logger.info("ask_about_article: answered in %d chars", len(answer))
    return answer
