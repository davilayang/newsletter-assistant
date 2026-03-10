# src/agent/tools.py
# Function tool definitions for the NewsletterAssistant agent.

import asyncio

from core.notes import save_note as _save_note
from knowledge import store, vector_store
from knowledge.fetcher import fetch_and_cache
from knowledge.session_store import set_preference as _set_preference
from livekit.agents import RunContext, ToolError, function_tool

from agent import newsletters

# Truncate fetched content to this length before passing to the LLM,
# to keep context usage predictable.
_MAX_CONTENT_CHARS = 12_000


@function_tool()
async def list_newsletters(
    context: RunContext,
    newsletter: str = "medium",
    recency: str = "1d",
) -> str:
    """List available newsletter emails from Gmail with their metadata.

    Returns a list of emails with subject, date, and message ID. Use
    fetch_newsletter to retrieve the actual content of a specific email.

    Call this when the user asks what is in their newsletter, wants to review
    today's reading, or asks what arrived. If the user names a specific newsletter
    (e.g. "The Batch", "Boring Cash Cow"), pass that name.

    Args:
        newsletter: Which newsletter to list. One of: "medium" (default),
            "boring cash cow", "the batch".
        recency: Limit results to emails newer than this. Uses Gmail's
            `newer_than:` operator (e.g. "1d", "7d", "2m"). Default is "1d".
            Pass '' to fetch all emails regardless of age.
    """
    result = newsletters.resolve(newsletter)
    if result is None:
        return (
            f'Unknown newsletter "{newsletter}". '
            f"Available options are: {newsletters.NEWSLETTER_NAMES}."
        )
    key, cfg = result

    query = cfg["query"]
    if recency:
        query = f"{query} newer_than:{recency}"

    emails = await newsletters.list_emails(key, query)

    if not emails:
        return f"No {cfg['label']} emails found in Gmail."

    lines = [f"Found {len(emails)} {cfg['label']} email(s):\n"]
    for i, email in enumerate(emails, 1):
        lines.append(
            f"{i}. {email['subject']}\n"
            f"   Date: {email['received_at']}\n"
            f"   ID: {email['message_id']}\n"
            f"   Source: {email['source_key']}"
        )
    return "\n".join(lines)


@function_tool()
async def fetch_newsletter(
    context: RunContext,
    message_id: str,
    source_key: str,
) -> str | None:
    """Fetch and parse the content of a specific newsletter email.

    For Medium, returns a numbered list of article listings (titles + URLs).
    For The Batch and other newsletters, returns the full parsed content.

    Call this after list_newsletters to retrieve the actual content of an email
    the user wants to read.

    Args:
        message_id: The Gmail message ID from list_newsletters results.
        source_key: The source key (e.g. "medium", "the_batch", "boring_cashcow").
    """
    # Normalize source_key: spaces to underscores for config lookup
    normalized_key = source_key.replace(" ", "_")
    # But the config uses spaces for some keys
    if (
        normalized_key not in newsletters.NEWSLETTERS
        and source_key not in newsletters.NEWSLETTERS
    ):
        # Try fuzzy resolve
        result = newsletters.resolve(source_key)
        if result:
            source_key = result[0]
    elif source_key not in newsletters.NEWSLETTERS:
        source_key = normalized_key

    context.session.generate_reply(
        instructions="Tell the user you're fetching the newsletter now."
    )

    fetch_task = asyncio.ensure_future(
        newsletters.fetch_email_content(message_id, source_key)
    )

    await context.speech_handle.wait_if_not_interrupted([fetch_task])
    if context.speech_handle.interrupted:
        fetch_task.cancel()
        return None

    return fetch_task.result()


@function_tool()
async def save_note(
    context: RunContext,
    content: str,
    article_title: str,
    article_url: str,
    source: str = "Medium",
) -> str:
    """Save a note about an article to today's local markdown notes file.

    Call this when the user asks to take a note, write something down,
    remember something, or save a thought about an article.

    Args:
        content: The note content to save.
        article_title: Title of the article the note is about.
        article_url: URL of the article the note is about.
        source: Newsletter source name (e.g. "Medium", "The Batch", "Boring Cash Cow").
    """
    try:
        loop = asyncio.get_running_loop()
        path = await loop.run_in_executor(
            None,
            lambda: _save_note(content, article_title, article_url, source),
        )
    except OSError as exc:
        raise ToolError(f"Failed to save note: {exc}") from exc
    return f"Note saved to {path}."


@function_tool()
async def read_listing_content(
    context: RunContext, url: str, source_key: str = "medium"
) -> str | None:
    """Fetch and return the full content of an item from a listing-based newsletter.

    Use this after fetch_newsletter returns a listing of articles. Do NOT use
    for content newsletters (The Batch, Boring Cash Cow) — those are already
    fully available from fetch_newsletter.

    Checks the local knowledge base first; if not found, fetches live from
    the web.

    Args:
        url: The article URL, exactly as shown in the newsletter listing.
        source_key: The source key of the listing-based newsletter (default: "medium").
    """
    loop = asyncio.get_running_loop()

    content_id = store.make_content_id(source_key, url)
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if cached and cached.content_md:
        content = cached.content_md
    else:
        # Give the user a progress update while fetching
        context.session.generate_reply(
            instructions="Tell the user you're fetching the article now."
        )

        fetch_task = asyncio.ensure_future(
            loop.run_in_executor(
                None,
                lambda: fetch_and_cache(
                    url,
                    title=cached.title if cached else "",
                    author=cached.author if cached else "",
                    newsletter_date=cached.content_date if cached else None,
                    newsletter_id=cached.newsletter_id if cached else None,
                    source_key=source_key,
                ),
            )
        )

        await context.speech_handle.wait_if_not_interrupted([fetch_task])
        if context.speech_handle.interrupted:
            fetch_task.cancel()
            return None

        content = fetch_task.result()

    if not content:
        raise ToolError(
            f"Could not retrieve content for {url}. "
            "The article may be blocked or the auth state may need refreshing."
        )

    return content[:_MAX_CONTENT_CHARS]


@function_tool()
async def index_content(context: RunContext, content_id: str) -> str:
    """Add a content item to the searchable knowledge base (vector store).

    Works for any content type — Medium articles, The Batch, Boring Cash Cow, etc.
    For Medium articles, pass the content_id as "medium::<url>".
    For newsletters, pass the content_id as "<source_key>::<date>" (e.g.
    "the_batch::2026-03-09").

    Call this ONLY after the user explicitly confirms they want to save it
    when you asked them. Never call without asking first.

    Args:
        content_id: The content identifier. For Medium articles this is
            "medium::<article_url>". For newsletters like The Batch, this is
            "<source_key>::<newsletter_date>".
    """
    context.disallow_interruptions()

    loop = asyncio.get_running_loop()
    cached = await loop.run_in_executor(
        None, lambda: store.get_content_by_id(content_id)
    )
    if not cached or not cached.content_md:
        raise ToolError(f"Content not in local store: {content_id}. Read it first.")
    if cached.vector_status == "indexed":
        return f"Already indexed: {cached.title or content_id}"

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
    return f"Indexed: {cached.title or content_id}"


# TODO: perhaps separate tool for content and conversations
@function_tool()
async def recall(context: RunContext, query: str) -> str:
    """Search past indexed content AND past voice conversations.

    IMPORTANT: This only searches content that has been explicitly indexed
    (via index_content). Content that was merely read or fetched but not
    indexed will NOT appear in results. If the user asks about
    something discussed earlier in this session, use your conversation context
    instead.

    Call this when the user asks what they have read about a topic, wants
    to recall a past article, asks about a previous conversation, or asks a
    question that might be answered by previously indexed content or discussion.

    Args:
        query: A natural-language description of what to search for.
    """
    loop = asyncio.get_running_loop()
    content_results = await loop.run_in_executor(
        None,
        lambda: vector_store.search(query, n_results=5),
    )
    conversation_results = await loop.run_in_executor(
        None,
        lambda: vector_store.search_conversations(query, n_results=3),
    )

    all_results = sorted(
        content_results + conversation_results, key=lambda r: r.distance
    )

    if not all_results:
        return "No relevant content or past conversations found."

    lines = [f"Found {len(all_results)} relevant passage(s):\n"]
    for i, r in enumerate(all_results, 1):
        if r.source == "conversation":
            lines.append(f"{i}. [Past conversation on {r.title}]")
        else:
            lines.append(
                f"{i}. [{r.title or 'Untitled'}]({r.url})"
                + (f" — {r.author}" if r.author else "")
            )
        lines.append(f"   {r.chunk[:300].strip()}…\n")

    return "\n".join(lines)


@function_tool()
async def set_preference(context: RunContext, key: str, value: str) -> str:
    """Save a user preference that persists across sessions.

    Call this when the user says things like "always...", "never...",
    "I prefer...", or "remember that I like...".

    Args:
        key: Short label for the preference (e.g. "summary_style", "skip_sponsors").
        value: The preference value (e.g. "bullet points", "true").
    """
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(
        None,
        lambda: _set_preference(key, value),
    )
    return f"Preference saved: {key} = {value}"
