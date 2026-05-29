# tools/content.py
# User-provided content fetching tool (articles, podcasts, YouTube).

import asyncio
import logging

from core.llm import call as llm_call
from knowledge import store
from knowledge.fetcher import fetch_and_cache, tiers_for_url
from knowledge.fetcher.orchestrator import normalize_url, source_key_for_url
from livekit.agents import RunContext, function_tool

from agent.subscriptions import make_subscription_content_id

from ._common import extract_content, validate_url

logger = logging.getLogger(__name__)


@function_tool()
async def fetch_user_content(context: RunContext, url: str) -> str | None:
    """Fetch content from any URL the user provides — article, podcast, or YouTube video.

    Use this for arbitrary URLs the user supplies directly (Arxiv, PDFs,
    YouTube, blog posts). For URLs that came from a `fetch_subscription`
    listing, use `fetch_subscription_item` instead — that path carries the
    source-key needed for correct cache attribution.

    Returns a structured extraction with always-present sections (Core idea,
    What's new or non-obvious, Named concepts and entities, Likely follow-up
    questions) and adaptive sections when the source supports them (Mechanism,
    Actionable takeaways, Key claims, Notable quotes, Concrete examples).
    Podcasts are transcribed via Groq Whisper; YouTube transcripts are pulled
    from captions.

    For specifics the extraction doesn't have (exact quotes, named examples,
    gaps, tradeoffs), call `ask_about_content` with the content_id printed
    in the extraction header.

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
    content_id = make_subscription_content_id(src_key, normalized)
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if not cached or not cached.content_md:
        cached = await loop.run_in_executor(
            None, lambda: store.get_content_by_url(normalized)
        )

    if cached and cached.content_md:
        logger.info("fetch_user_content: cache hit for %s", content_id)
        await loop.run_in_executor(None, lambda: store.touch_content(cached.content_id))
        content = cached.content_md
    else:
        if src_key == "podcast":
            context.session.say("Transcribing the podcast now. This may take a moment.")
        elif src_key == "youtube":
            context.session.say("Fetching the YouTube transcript now.")
        elif src_key == "arxiv":
            context.session.say("Fetching the paper now. This may take a moment.")
        elif src_key == "pdf":
            context.session.say("Fetching the PDF now. This may take a moment.")
        else:
            context.session.say("Fetching the content now.")

        tiers = tiers_for_url(normalized)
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
async def lookup_from_source(
    context: RunContext, content_id: str, question: str
) -> str:
    """Terse literal-fact lookup from the source — names, dates, numbers, datasets, attributed quotes.

    Use this when the user asks for a SPECIFIC NAMED FACT that appears in
    the source: "who is the speaker?", "what year was the paper published?",
    "what dataset did they use?", "how many companies were mentioned?",
    "what's the benchmark name?". The answer should be one short clause —
    name the thing, no explanation.

    Distinct from `ask_about_content`: that tool is for OPEN-ENDED follow-ups
    that benefit from a paragraph of synthesis (mechanisms, trade-offs, gaps).
    This tool is for terse FACTUAL retrieval and is the right path when the
    main_agent would otherwise restate the Topic Card's thesis instead of
    naming the specific entity the user asked about.

    Args:
        content_id: From the fetch output header (the `[content_id: …]` line).
        question: The user's specific factual question, phrased clearly.
    """
    logger.info("lookup_from_source: content_id=%s question=%r", content_id, question)
    loop = asyncio.get_running_loop()
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if not cached or not cached.content_md:
        logger.warning("lookup_from_source: content not found — %s", content_id)
        return (
            f"Content not found for {content_id}. "
            "The article may not have been fetched yet."
        )

    await loop.run_in_executor(None, lambda: store.touch_content(cached.content_id))
    context.session.say("Let me check.")

    instruction = (
        "Answer this literal-fact question from the source. Be TERSE: a name, "
        "a date, a number, a short noun phrase — one short clause, no "
        "explanation, no preamble. If the answer is not in the source, say "
        "'I don't see that in the content' — do not guess from prior knowledge.\n\n"
        f"Question: {question}"
    )
    try:
        result = await llm_call(
            content=cached.content_md,
            instruction=instruction,
            caller_name="lookup_from_source",
        )
    except Exception:
        logger.warning("lookup_from_source: sub-agent failed", exc_info=True)
        return "Sorry, I couldn't look that up right now. Please try again."
    logger.info("lookup_from_source: answered in %d chars", len(result.text))
    return result.text


@function_tool()
async def ask_about_content(context: RunContext, content_id: str, question: str) -> str:
    """Drill-down tool — query the full source for OPEN-ENDED follow-ups.

    Reach for this when the user pushes past the Topic Card / extraction-summary
    level: explain a mechanism, surface gaps, weigh trade-offs, walk through a
    case study. The summary is a ~10x compression of the source; this tool is
    the path back to the full text for synthesis-shaped questions.

    For TERSE LITERAL-FACT lookups ("who is the speaker?", "what year?",
    "what dataset?") use `lookup_from_source` instead — that tool returns a
    one-clause factual answer instead of a synthesised paragraph.

    Each call is a fresh sub-agent invocation — call once per distinct user
    question. The thing to avoid is calling repeatedly for the SAME question;
    if the previous answer was insufficient, refine the question rather than
    re-asking it verbatim.

    Args:
        content_id: From the fetch output header (the `[content_id: …]` line).
        question: The user's specific question, phrased clearly.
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

    await loop.run_in_executor(None, lambda: store.touch_content(cached.content_id))
    context.session.say("Let me look that up in the content.")

    instruction = (
        "Answer the following question about this article. "
        "Be specific and cite relevant parts from the text.\n\n"
        f"Question: {question}"
    )
    try:
        result = await llm_call(
            content=cached.content_md,
            instruction=instruction,
            caller_name="ask_about_content",
        )
    except Exception:
        logger.warning("ask_about_content: sub-agent failed", exc_info=True)
        return "Sorry, I couldn't process that question right now. Please try again."
    logger.info("ask_about_content: answered in %d chars", len(result.text))
    return result.text
