# tools/content.py
# User-provided content fetching tool (articles, podcasts, YouTube).

import asyncio
import logging

from knowledge import store
from knowledge.fetcher import fetch_and_cache
from knowledge.fetcher.orchestrator import normalize_url, source_key_for_url
from livekit.agents import RunContext, function_tool

from agent.sub_agent import sub_agent_call

from ._common import extract_content, validate_url

logger = logging.getLogger(__name__)


# fetch_user_content is the only ad-hoc URL caller — the user pastes a link and
# we have no subscription cfg to consult for fetch_tiers. URL-kind dispatch is
# the caller's job (the orchestrator no longer carries it). Keep this map close
# to the only function that uses it.
_AD_HOC_TIERS_BY_URL_KIND: dict[str, list[str]] = {
    "youtube": ["youtube_captions"],
    "podcast": ["groq_whisper"],
    "medium": ["jina", "rapidapi"],
    "arxiv": ["arxiv", "jina"],
    # Two FB scrapers in series:
    #   facebook_scraper_api4 (200/mo, URL-keyed)   — rapidapi.com/oussemaf/api/facebook-scraper-api4
    #   facebook_scraper3     (100/mo, pfbid-keyed) — rapidapi.com/krasnoludkolo/api/facebook-scraper3
    # Combined ~300/mo. No jina/tavily fallback — both return truncated previews on FB.
    "facebook": ["facebook_scraper_api4", "facebook_scraper3"],
    "web": ["jina", "tavily"],
}


@function_tool()
async def fetch_user_content(context: RunContext, url: str) -> str | None:
    """Fetch content from any URL the user provides — article, podcast, or YouTube video.

    Returns a structured extraction of key points. Podcasts are transcribed
    via Groq Whisper; YouTube transcripts are pulled from captions.
    For detailed follow-up questions, use ask_about_content with the content_id.

    Args:
        url: Valid URL from user (article page, .mp3 audio, or YouTube link).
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
        elif src_key == "arxiv":
            context.session.say("Fetching the paper now. This may take a moment.")
        else:
            context.session.say("Fetching the content now.")

        tiers = _AD_HOC_TIERS_BY_URL_KIND[src_key]
        task = asyncio.ensure_future(
            loop.run_in_executor(
                None,
                lambda: fetch_and_cache(url, tiers=tiers, content_origin="user"),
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
        if src_key == "arxiv":
            return (
                f"Could not fetch the arXiv paper at {url}. "
                "The arXiv API or PDF download failed."
            )
        return (
            f"Could not fetch the article at {url}. "
            "It may be paywalled, blocked by Cloudflare, or unavailable."
        )

    return await extract_content(
        content, content_id, caller="fetch_user_content", context=context
    )


@function_tool()
async def ask_about_content(context: RunContext, content_id: str, question: str) -> str:
    """Ask a specific question about a previously fetched article.

    Use this when the user wants details beyond what the initial extraction
    provided — exact quotes, specific sections, or deep-dive questions.
    The full article is loaded from the database and answered by a
    specialist sub-agent.

    IMPORTANT: Each call loads the full article and runs a separate LLM call.
    If the user has multiple follow-up questions, batch them into one call
    by combining them in the question argument. Do NOT call this tool
    repeatedly for the same content_id — answer from the previous result
    or combine questions.

    Args:
        content_id: Copy verbatim from the "[content_id: ...]" line at the
            start of the most recent fetch output.
        question: The user's specific question about the article. Combine
            multiple questions into one if the user asks several things.
    """
    logger.info("ask_about_content: content_id=%s question=%r", content_id, question)
    loop = asyncio.get_running_loop()
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if not cached or not cached.content_md:
        logger.warning("ask_about_content: content not found — %s", content_id)
        return (
            f"Content not found for {content_id}. "
            "The article may not have been fetched yet."
        )

    context.session.say("Let me look that up in the content.")

    instruction = (
        "Answer the following question about this article. "
        "Be specific and cite relevant parts from the text.\n\n"
        f"Question: {question}"
    )
    try:
        result = await sub_agent_call(
            content=cached.content_md,
            instruction=instruction,
            caller_name="ask_about_content",
        )
    except Exception:
        logger.warning("ask_about_content: sub-agent failed", exc_info=True)
        return "Sorry, I couldn't process that question right now. Please try again."
    logger.info("ask_about_content: answered in %d chars", len(result.text))
    return result.text
