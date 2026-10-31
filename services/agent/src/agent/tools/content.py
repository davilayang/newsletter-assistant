# tools/content.py
# User-provided content fetching tool (articles, podcasts, YouTube).

import asyncio
import logging

from core.grounding import (
    ContentAnswer,
    answer_stats,
    build_citable_units,
    compose_answer_instruction,
)
from core.grounding_format import format_numbered_source
from core.llm import call_structured as llm_call_structured
from knowledge import store
from knowledge.fetcher import fetch_and_cache, tiers_for_url
from knowledge.fetcher.extract_client import content_type_for_source
from knowledge.fetcher.orchestrator import normalize_url, source_key_for_url
from livekit.agents import RunContext, function_tool

from agent import subscriptions, tracing
from agent.subscriptions import make_subscription_content_id
from agent.subscriptions._handlers import get_handler

from ._common import (
    extract_content,
    get_resume_pin,
    open_precomputed_extraction,
    persist_topic_card,
    say_filler,
    spawn_publish_followups,
    validate_url,
    wrap_untrusted,
)
from .subscriptions import _FILLER_GRACE_S

logger = logging.getLogger(__name__)


@function_tool()
async def fetch_user_content(context: RunContext, url: str) -> str | None:
    """Fetch content from any URL the user provides — article, podcast, or YouTube video.

    For arbitrary URLs the user supplies directly (Arxiv, PDFs, YouTube,
    blog posts). For items from a `fetch_subscription` listing, the listing
    emits a `content_id` — pass that to `fetch_subscription_item` instead.

    Returns a structured extraction. Which sections it carries depends on which
    extractor produced it, so read the headers you are given rather than
    assuming a section is there. A header carrying a parenthesised number states
    how many entries follow it, and the entries under it are numbered.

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

    if cached and cached.source_key in subscriptions.SUBSCRIPTIONS:
        return await _fetch_via_subscription_handler(context, cached)

    if cached and cached.content_md:
        logger.info("fetch_user_content: cache hit for %s", content_id)
        await loop.run_in_executor(None, lambda: store.touch_content(cached.content_id))
        content = cached.content_md
    else:
        tiers = tiers_for_url(normalized)
        task = asyncio.ensure_future(
            loop.run_in_executor(
                None,
                lambda: fetch_and_cache(url, tiers=tiers, content_origin="user"),
            )
        )

        # Skip the filler when fetch returns inside the grace window —
        # cache HITs and sub-second tiers don't need it, and the extra
        # SpeechHandle competes with the post-tool reply (see
        # subscriptions.py for the kp_queue_cache HIT incident).
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=_FILLER_GRACE_S)
        except asyncio.TimeoutError:
            if src_key == "podcast":
                say_filler(
                    context, "Transcribing the podcast now. This may take a moment."
                )
            elif src_key == "youtube":
                say_filler(context, "Fetching the YouTube transcript now.")
            elif src_key == "arxiv":
                say_filler(context, "Fetching the paper now. This may take a moment.")
            elif src_key == "pdf":
                say_filler(context, "Fetching the PDF now. This may take a moment.")
            else:
                say_filler(context, "Fetching the content now.")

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
        content,
        content_id,
        caller="fetch_user_content",
        content_type=content_type_for_source(src_key),
        context=context,
    )


async def _fetch_via_subscription_handler(context: RunContext, cached) -> str | None:
    """Re-route a user-pasted URL through its known subscription's handler.

    Uses ``cached.url`` raw (not the normalised form) — kp's queue.db and
    Notion API are keyed on the original URL, so any normalisation drift
    silently drops the cache hit.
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
                    content_id=cached.content_id,
                ),
            )
        )
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=_FILLER_GRACE_S)
        except asyncio.TimeoutError:
            say_filler(context, "Fetching the content now.")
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

    await loop.run_in_executor(
        None, lambda: handler.post_fetch(cached.content_id, stub_url)
    )
    override = await loop.run_in_executor(
        None, lambda: handler.extract_override(cached.content_id, stub_url, content)
    )
    if override is not None:
        if override.topic_card is not None:
            await loop.run_in_executor(
                None,
                persist_topic_card,
                cached.content_id,
                override.topic_card,
                override.topic_card_label,
            )
        if override.followups is not None:
            spawn_publish_followups(
                context, cached.content_id, override.followups.questions
            )
        # Speak kp's narrative (the rich intro). No narrative → override is
        # None (handled above), so this path always has one. Routed through
        # open_precomputed_extraction so skipping OUR extract doesn't also skip
        # the header and the session's active content_id.
        return open_precomputed_extraction(cached.content_id, override.narrative_md)

    return await extract_content(
        content,
        content_id,
        caller="fetch_user_content",
        content_type=content_type_for_source(source_key_for_url(stub_url)),
        context=context,
    )


@function_tool()
async def resume_last_piece(context: RunContext) -> str | None:
    """Reopen the piece the session-start greeting offered to pick back up.

    Returns what was said about the piece the session-start greeting offered,
    together with the piece itself, so the conversation can pick up where it
    left off. Call when the user accepts that offer, whether they say so
    outright or accept it implicitly by going straight on to ask about the
    offered piece. Takes no arguments.
    """
    content_id = get_resume_pin(tracing._session_id)
    if content_id is None:
        return "There is nothing to resume in this session."
    loop = asyncio.get_running_loop()
    row = await loop.run_in_executor(None, store.get_content_by_id, content_id)
    if row is None:
        return "That piece is no longer available to reopen."
    if row.source_key in subscriptions.SUBSCRIPTIONS:
        return await _fetch_via_subscription_handler(context, row)
    # ponytail: a removed source re-derives the id from the URL, so resume mode
    # is skipped; pass the pinned id through if sources get retired.
    return await fetch_user_content._func(context, url=row.url)


@function_tool()
async def ask_about_content(context: RunContext, content_id: str, question: str) -> str:
    """Drill-down tool — answer a question about the piece in hand from its full text.

    The extraction is reliable for what it contains: where it answers, answer
    from it. Use this when the question goes past what it carries, and always
    before telling the user the source lacks something — the extraction's
    silence is not the source's.

    How the author did something is this tool; doing it in the user's own work
    is `start_apply_coaching`.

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
    say_filler(context, "Let me look that up in the content.")

    instruction = compose_answer_instruction(question)
    units = build_citable_units(cached.content_md)
    numbered = format_numbered_source(units)
    try:
        # Pass the NUMBERED source as the cacheable content message (not the uncached
        # instruction tail) so a large numbered transcript isn't re-sent full-price
        # on every same-content drill-down (real sessions do 2+ calls per content).
        answer, _ = await llm_call_structured(
            content=numbered,
            instruction=instruction,
            schema=ContentAnswer,
            caller_name="ask_about_content",
        )
    except Exception:
        logger.warning("ask_about_content: sub-agent failed", exc_info=True)
        return "Sorry, I couldn't process that question right now. Please try again."
    stats = answer_stats(answer, units)
    tracing.buffer_answer_stats(stats, answer)
    logger.info(
        "ask_about_content: statements=%d uncited=%d dangling=%d coverage=%.2f",
        stats["statement_count"],
        stats["uncited_count"],
        stats["dangling_count"],
        stats["coverage"],
    )
    return wrap_untrusted(answer.rendered_answer)
