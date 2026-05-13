# tools/knowledge.py
# Knowledge management tools: notes, indexing, recall.
# TODO: Requires overhaul to make the agent more like thinking paterner

import asyncio
import logging

from core.notes import save_note as _save_note
from knowledge import store, vector_store
from livekit.agents import RunContext, ToolError, function_tool

logger = logging.getLogger(__name__)


@function_tool()
async def save_note(
    context: RunContext,
    note_text: str,
    article_title: str,
    article_url: str,
    source: str = "medium",
    personal_connection: str = "",
) -> str:
    """Save a note about an article to today's markdown notes file.
    ONLY call when the user explicitly asks to save a note. NEVER call
    automatically after fetching or summarising.

    Args:
        note_text: Detailed markdown note (at least 150 words). Use ###
            headings and bullet points when there are 3+ sections or
            takeaways. If this note covers multiple articles, embed each
            additional URL as a markdown link inline, e.g.
            [Article Title](https://...), so all sources are captured.
        article_title: Title of the article. For multi-article notes use a
            short descriptive label, e.g. "RAG and retrieval roundup".
        article_url: Full URL of the primary article. The fetch tools print
            it in the header block directly below the "[content_id: ...]"
            line — copy it verbatim. For multi-article notes, use the most
            recently fetched URL here and embed the others in note_text.
            NEVER pass an empty string.
        source: Newsletter name (e.g. "Medium", "The Batch"). Default "Medium".
        personal_connection: One-sentence connection to the user's active
            project, written ONLY when the active lens is applicability AND
            a project fact was used to frame the article. Empty string
            otherwise. The agent should populate this from lens-aware
            context, not invent it.
    """
    # TODO: possible to save more tokens in docstring by simplifying the inputs
    logger.info("save_note: title=%r source=%s", article_title, source)
    try:
        loop = asyncio.get_running_loop()
        path = await loop.run_in_executor(
            None,
            lambda: _save_note(
                note_text,
                article_title,
                article_url,
                source,
                personal_connection=personal_connection or None,
            ),
        )
    except OSError as exc:
        logger.error("save_note: failed — %s", exc)
        raise ToolError(f"Failed to save note: {exc}") from exc
    logger.info("save_note: saved to %s", path)
    return f"Note saved to {path}."


@function_tool()
async def index_content(context: RunContext, content_id: str) -> str:
    """Add content to the vector knowledge base.
    ONLY call when user confirms the request. NEVER call without asking first.

    Args:
        content_id: Copy verbatim from the "[content_id: ...]" line at the start
            of the most recent fetch_subscription, fetch_subscription_item, or
            fetch_user_content output.
    """
    logger.info("index_content: content_id=%s", content_id)
    context.disallow_interruptions()

    loop = asyncio.get_running_loop()
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if not cached or not cached.content_md:
        logger.warning("index_content: not in local store — %s", content_id)
        raise ToolError(f"Content not in local store: {content_id}. Read it first.")
    if cached.vector_status == "indexed":
        logger.info("index_content: already indexed — %s", content_id)
        return f"Already indexed: {cached.title or content_id}"

    context.session.generate_reply(
        instructions="Tell the user you're indexing the article now, it may take a moment."
    )

    meta: dict = {
        "title": cached.title,
        "author": cached.author,
        "content_date": cached.content_date.isoformat() if cached.content_date else "",
    }
    if cached.url:
        meta["url"] = cached.url

    await loop.run_in_executor(
        None,
        lambda: vector_store.upsert_content(
            content_id=content_id,
            content_md=cached.content_md,
            metadata=meta,
        ),
    )
    await loop.run_in_executor(
        None, lambda: store.set_vector_status(content_id, "indexed")
    )
    logger.info("index_content: indexed %s", cached.title or content_id)
    return f"Indexed: {cached.title or content_id}"


# TODO: Needs to redesign, not really used in converation at the moment
@function_tool()
async def recall(context: RunContext, query: str) -> str:
    """Search previously indexed articles, past conversations, and saved notes.
    ONLY call when the user explicitly asks about PAST sessions, e.g.
    "did we discuss this before", "what have I saved", "do I have notes on X".
    Do NOT call for newsletter names (TLDR, Medium, The Batch, etc.) —
    use fetch_subscription for those.
    """
    logger.info("recall: query=%r", query)
    # Verbal pre-acknowledgment — three sequential vector searches run
    # under here; spec §5.2 Tier 2 phrasing for retrieval-flavoured work.
    context.session.say("Let me check what you've read on this.")
    loop = asyncio.get_running_loop()
    content_results = await loop.run_in_executor(
        None,
        lambda: vector_store.search(query, n_results=5),
    )
    conversation_results = await loop.run_in_executor(
        None,
        lambda: vector_store.search_conversations(query, n_results=3),
    )
    notes_results = await loop.run_in_executor(
        None,
        lambda: vector_store.search_notes(query, n_results=3),
    )

    all_results = sorted(
        content_results + conversation_results + notes_results,
        key=lambda r: r.distance,
    )

    if not all_results:
        logger.info("recall: no results for %r", query)
        return "No relevant content or past conversations found."
    logger.info("recall: found %d result(s) for %r", len(all_results), query)

    lines = [f"Found {len(all_results)} relevant passage(s):\n"]
    for i, r in enumerate(all_results, 1):
        if r.source == "conversation":
            lines.append(f"{i}. [Past conversation on {r.title}]")
        elif r.source == "note":
            lines.append(f"{i}. [Saved note from {r.title}]")
        else:
            lines.append(
                f"{i}. [{r.title or 'Untitled'}]({r.url})"
                + (f" — {r.author}" if r.author else "")
            )
        lines.append(f"   {r.chunk[:300].strip()}…\n")

    return "\n".join(lines)
