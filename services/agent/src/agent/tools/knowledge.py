# tools/knowledge.py
# Knowledge management tools: notes, indexing, recall.
# TODO: Requires overhaul to make the agent more like thinking paterner

import asyncio
import logging

from core.notes import save_note as _save_note
from knowledge import vector_store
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

    The note is written as a saved document, not a transcript — full
    sentences, markdown formatting, suitable for re-reading weeks later.

    Args:
        note_text: Detailed markdown note (at least 150 words). Use `###`
            headings, `**bold**`, and bullet points when there are 3+
            sections or takeaways. If this note covers multiple articles,
            embed each additional URL as a markdown link inline, e.g.
            `[Article Title](https://...)`, so all sources are captured.
        article_title: Title of the article. For multi-article notes use a
            short descriptive label, e.g. "RAG and retrieval roundup".
        article_url: Full URL of the primary article. The fetch tools print
            it in the header block directly below the `[content_id: ...]`
            line — copy it verbatim. For multi-article notes, use the most
            recently fetched URL here and embed the others in note_text.
            NEVER pass an empty string.
        source: Newsletter name (e.g. "Medium", "The Batch"). Default "Medium".
        personal_connection: One-sentence connection to the user's active
            project, written ONLY when a concrete project fact from session
            context was used to frame the article. Empty string otherwise.
            Do not invent — only populate from grounded context.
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
