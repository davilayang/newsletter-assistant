# tools/content.py
# User-provided content fetching tool (articles, podcasts, YouTube).

import asyncio
import logging

from core.llm import call as llm_call
from knowledge import store
from knowledge.fetcher import fetch_and_cache, tiers_for_url
from knowledge.fetcher.orchestrator import normalize_url, source_key_for_url
from livekit.agents import RunContext, function_tool

from agent import subscriptions
from agent.subscriptions import make_subscription_content_id
from agent.subscriptions._handlers import get_handler

from ._common import extract_content, validate_url

logger = logging.getLogger(__name__)


@function_tool()
async def fetch_user_content(context: RunContext, url: str) -> str | None:
    """Fetch content from any URL the user provides — article, podcast, or YouTube video.

    For arbitrary URLs the user supplies directly (Arxiv, PDFs, YouTube,
    blog posts). For items from a `fetch_subscription` listing, the listing
    emits a `content_id` — pass that to `fetch_subscription_item` instead.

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

    normalized = normalize_url(url)
    src_key = source_key_for_url(normalized)
    content_id = make_subscription_content_id(src_key, normalized)
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if not cached:
        cached = await loop.run_in_executor(
            None, lambda: store.get_content_by_url(normalized)
        )

    # If a subscription source already knows this URL (a kp_queue stub, a
    # podcast episode previously listed, etc.) route through that source's
    # handler so the cache tier + extract_override + post_fetch fire — same
    # path fetch_subscription_item takes. Without this, a user-pasted URL
    # that's already in the kp queue would re-fetch from scratch and bypass
    # kp's prepared Topic Card.
    if cached and cached.source_key in subscriptions.SUBSCRIPTIONS:
        return await _fetch_via_subscription_handler(context, cached)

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
        # Speech interruption alone is not a reason to drop a completed fetch —
        # the underlying executor work is shielded and may have already
        # persisted content. Only abandon if the fetch is still running.
        if not task.done():
            logger.info("fetch_user_content: interrupted before fetch completed")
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


async def _fetch_via_subscription_handler(context: RunContext, cached) -> str | None:
    """Re-route a user-pasted URL through its known subscription's handler.

    Same shape as `fetch_subscription_item`'s post-resolution path: handler
    prepends source-specific tiers (eg kp_queue_cache), runs post_fetch
    (Notion Consumed=true), and uses extract_override if the source has a
    prepared extract (eg kp's Topic Card).

    Uses the stub's stored ``url`` (not the user's normalised paste) for
    every handler hook + the fetcher call — kp's queue.db and Notion API
    are keyed on kp's url, and a normalization-shape mismatch between NA
    and kp would silently drop the cache hit.
    """
    loop = asyncio.get_running_loop()
    source = cached.source_key
    cfg = subscriptions.SUBSCRIPTIONS.get(source)
    if cfg is None:
        logger.warning("fetch_user_content: stub references missing source %r", source)
        return (
            f"That URL was listed under a subscription ({source}) that's "
            "no longer configured. Try `fetch_user_content` again after the "
            "operator re-enables it, or paste another URL."
        )
    handler = get_handler(cfg["type"])
    content_id = cached.content_id
    stub_url = cached.url

    if cached.content_md:
        logger.info("fetch_user_content: cache hit via subscription %s", content_id)
        await loop.run_in_executor(None, lambda: store.touch_content(content_id))
        content = cached.content_md
    else:
        logger.info(
            "fetch_user_content: routing %s through %s handler", stub_url, source
        )
        context.session.say("Fetching the content now.")
        tiers: list[str] = [
            *handler.prefix_tiers(stub_url),
            *tiers_for_url(stub_url),
        ]
        task = asyncio.ensure_future(
            loop.run_in_executor(
                None,
                lambda: fetch_and_cache(
                    stub_url,
                    title=cached.title or "",
                    author=cached.author or "",
                    content_date=cached.content_date,
                    newsletter_id=cached.newsletter_id,
                    source_key=source,
                    tiers=tiers,
                    content_origin=cfg["type"],
                ),
            )
        )
        await context.speech_handle.wait_if_not_interrupted([task])
        if not task.done():
            logger.info("fetch_user_content: interrupted before fetch completed")
            task.cancel()
            return None
        content = task.result()

    if not content:
        return (
            f"Could not fetch {stub_url}. It may be rate-limited, "
            "paywalled, or temporarily unavailable. Try again in a minute."
        )

    await loop.run_in_executor(None, lambda: handler.post_fetch(stub_url))
    override = await loop.run_in_executor(
        None, lambda: handler.extract_override(stub_url, content)
    )
    if override is not None:
        return override

    return await extract_content(
        content, content_id, caller="fetch_user_content", context=context
    )


@function_tool()
async def ask_about_content(context: RunContext, content_id: str, question: str) -> str:
    """Drill-down tool — query the full source for specifics the summary doesn't have.

    Reach for this when the user pushes past the Topic Card / extraction-summary
    level: quotes, mechanisms, named examples, gaps, tradeoffs. The summary is
    a ~10x compression of the source; this tool is the path back to the full text.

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
        "Answer the user's question about this article from the source only.\n\n"
        "Shape your reply to the question type:\n"
        "- Literal-fact questions (who / what year / what name / how many / "
        "which dataset) → one short clause. Name the thing, no preamble, "
        "no explanation.\n"
        "- Synthesis questions (explain / why / how does / trade-offs / gaps) "
        "→ a focused paragraph. Be specific and cite relevant parts from "
        "the text.\n\n"
        "If the answer is not in the source, say "
        '"I don\'t see that in the content" — do not guess from prior '
        "knowledge.\n\n"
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
