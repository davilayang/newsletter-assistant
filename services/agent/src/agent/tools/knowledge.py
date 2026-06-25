# tools/knowledge.py
# Knowledge management tools: notes, indexing, recall.
# TODO: Requires overhaul to make the agent more like thinking paterner

import asyncio
import logging

from core.briefs import save_brief as _save_brief
from core.notes import save_note as _save_note
from knowledge import vector_store
from knowledge.store import get_content_by_id
from livekit.agents import RunContext, ToolError, function_tool

from agent.subscriptions.registry import SUBSCRIPTIONS

logger = logging.getLogger(__name__)


def _resolve_source_label(active_id: str | None) -> str | None:
    """Map the active content's source_key to its subscription display label.
    Returns None when there is no active content or no matching contents row —
    callers fall back to the LLM-supplied source for user-pasted content."""
    if not active_id:
        return None
    row = get_content_by_id(active_id)
    if row is None:
        return None
    cfg = SUBSCRIPTIONS.get(row.source_key)
    if cfg and cfg.get("label"):
        return str(cfg["label"])
    return row.source_key


def _resolve_content_ids(active_id: str | None, llm_ids: list[str] | None) -> list[str]:
    """Validate content anchors against the store. The active (system-known)
    id leads; LLM-supplied ids are kept only when a contents row exists for
    them — dropping the truncated/fabricated ids the model sometimes hands in.
    """
    resolved: list[str] = []
    if active_id and get_content_by_id(active_id) is not None:
        resolved.append(active_id)
    for cid in llm_ids or []:
        if cid not in resolved and get_content_by_id(cid) is not None:
            resolved.append(cid)
    return resolved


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
    from agent import tracing
    from agent.tools._common import get_active_content_id

    derived = _resolve_source_label(get_active_content_id(tracing._session_id))
    final_source = derived or source
    logger.info("save_note: title=%r source=%s", article_title, final_source)
    try:
        loop = asyncio.get_running_loop()
        path = await loop.run_in_executor(
            None,
            lambda: _save_note(
                note_text,
                article_title,
                article_url,
                final_source,
                personal_connection=personal_connection or None,
            ),
        )
    except OSError as exc:
        logger.error("save_note: failed — %s", exc)
        raise ToolError(f"Failed to save note: {exc}") from exc
    logger.info("save_note: saved to %s", path)
    return f"Note saved to {path}."


@function_tool()
async def save_brief(
    context: RunContext,
    title: str,
    question: str,
    body: str,
    content_ids: list[str],
    opening_moves: list[str] | None = None,
) -> str:
    """Save an exit-ramp brief — a structured open question to pick up later
    in an agentic-CLI research session.

    ONLY call when the user explicitly asks to save a brief, save a question,
    or queue something for later research ("save this as a brief", "queue
    this for later", "I want to dig into this in code"). NEVER call
    automatically after fetching or summarising.

    A brief is NOT a note. A note is a saved document for re-reading; a
    brief is a starting prompt for a separate research session — it should
    name the unresolved question, the source content to anchor against,
    and one or more opening moves the researcher can take.

    Args:
        title: Short label for the brief (5-10 words). Names the topic, not
            the question itself.
        question: The actual unresolved question, phrased as a question.
            One or two sentences.
        body: Markdown body fleshing out the question — what makes it
            unresolved, what's already known, what success would look like.
            At least 80 words.
        content_ids: Stable IDs for the source content this brief anchors
            against. Use the `[content_id: ...]` value printed in the
            fetch-tool header block. NEVER pass an empty list — a brief
            without a content anchor is a note.
        opening_moves: Optional 1-3 short imperative moves the researcher
            can take to start ("Read X paper", "Grep for Y in repo Z").
            Omit if the question itself is the only starting point.
    """
    logger.info("save_brief: title=%r content_ids=%s", title, content_ids)
    from agent import tracing
    from agent.tools._common import get_active_content_id

    resolved_ids = _resolve_content_ids(
        get_active_content_id(tracing._session_id), content_ids
    )
    if not resolved_ids:
        raise ToolError(
            "No valid content anchor for this brief — fetch the source content "
            "first so the brief can anchor against a known content id."
        )
    try:
        loop = asyncio.get_running_loop()
        row = await loop.run_in_executor(
            None,
            lambda: _save_brief(
                title=title,
                question=question,
                body=body,
                content_ids=resolved_ids,
                opening_moves=opening_moves,
            ),
        )
    except OSError as exc:
        logger.error("save_brief: failed — %s", exc)
        raise ToolError(f"Failed to save brief: {exc}") from exc
    logger.info("save_brief: saved to %s", row.path)
    return f"Brief saved to {row.path}."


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
        lambda: vector_store.enrich_articles(vector_store.search(query, n_results=5)),
    )
    conversation_results = await loop.run_in_executor(
        None,
        lambda: vector_store.search_conversations(query, n_results=3),
    )
    notes_results = await loop.run_in_executor(
        None,
        lambda: vector_store.search_notes(query, n_results=3),
    )
    research_results = await loop.run_in_executor(
        None,
        lambda: vector_store.search_research(query, n_results=3),
    )

    all_results = sorted(
        content_results + conversation_results + notes_results + research_results,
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
        elif r.source == "research":
            lines.append(f"{i}. [Research doc: {r.title or 'Untitled'}]")
        else:
            title = r.title or "Untitled"
            head = f"[{title}]({r.url})" if r.url else title
            lines.append(f"{i}. {head}" + (f" — {r.author}" if r.author else ""))
        lines.append(f"   {r.chunk[:300].strip()}…\n")

    return "\n".join(lines)
