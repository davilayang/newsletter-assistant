# src/agent/tools.py
# Function tool definitions for the NewsletterAssistant agent.

import asyncio

from core.gmail import ops as gmail_ops
from core.notes import save_note as _save_note
from knowledge import store, vector_store
from knowledge.fetcher import fetch_and_cache
from knowledge.session_store import set_preference as _set_preference
from livekit.agents import RunContext, ToolError, function_tool

from agent import newsletters

# Truncate fetched article content to this length before passing to the LLM,
# to keep context usage predictable.
_MAX_ARTICLE_CHARS = 12_000


@function_tool()
async def get_todays_newsletter(
    context: RunContext,
    newsletter: str = "medium",
    recency: str = "1d",
) -> str:
    """Fetch newsletter emails from Gmail.

    For Medium, returns a numbered list of article titles and URLs.
    For The Batch, parses sections, stores them, and returns a summary.
    For other newsletters, returns the email body as plain text for discussion.

    Call this when the user asks what is in their newsletter, wants to review
    today's reading, or asks what arrived. If the user names a specific newsletter
    (e.g. "The Batch", "Boring Cash Cow", "North London"), pass that name.

    Args:
        newsletter: Which newsletter to load. One of: "medium" (default),
            "boring cash cow", "the batch", "north london".
        recency: Limit results to emails newer than this. Uses Gmail's
            `newer_than:` operator (e.g. "1d", "7d", "2m"). Default is "1d", i.e.
            latest in last 24 hours. Pass '' to fetch all emails regardless of age.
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

    loop = asyncio.get_event_loop()
    emails = await loop.run_in_executor(
        None,
        lambda: gmail_ops.list_messages(max_results=5, query=query),
    )

    if not emails:
        return f"No unread {cfg['label']} emails found in Gmail."

    # TODO: Remove "is_medium" flag, use key
    if cfg["is_medium"]:
        return await newsletters.fetch_medium(emails, cfg["label"])
    elif key == "the batch":
        return await newsletters.fetch_the_batch(emails, cfg["label"])
    else:
        return await newsletters.fetch_generic(emails, cfg["label"])


@function_tool()
async def save_note(
    context: RunContext,
    content: str,
    article_title: str,
    article_url: str,
) -> str:
    """Save a note about an article to today's local markdown notes file.

    Call this when the user asks to take a note, write something down,
    remember something, or save a thought about an article.

    Args:
        content: The note content to save.
        article_title: Title of the article the note is about.
        article_url: URL of the article the note is about.
    """
    loop = asyncio.get_event_loop()
    path = await loop.run_in_executor(
        None,
        lambda: _save_note(content, article_title, article_url),
    )
    return f"Note saved to {path}."


@function_tool()
async def read_medium_article(context: RunContext, url: str) -> str:
    """Fetch and return the full text of a Medium article.

    IMPORTANT: This tool ONLY works for Medium newsletter articles. Do NOT call
    it for The Batch or Boring Cash Cow content — those are already fully
    available from get_todays_newsletter. If the user asks to "read" a non-Medium
    item, refer them to the summary already provided.

    First checks the local knowledge base (fast); if not found, fetches
    live from the web using the saved Medium auth credentials.

    Call this when the user wants to read a Medium article in depth, asks for a
    detailed summary, or asks a specific question about a particular Medium
    article from their newsletter listing.

    Args:
        url: The Medium article URL, exactly as shown in the newsletter listing.
    """
    loop = asyncio.get_event_loop()

    cached = await loop.run_in_executor(
        None, lambda: store.get_medium_article_by_url(url)
    )
    if cached and cached.raw_markdown:
        content = cached.raw_markdown
    else:
        content = await loop.run_in_executor(
            None,
            lambda: fetch_and_cache(
                url,
                title=cached.title if cached else "",
                author=cached.author if cached else "",
                newsletter_date=cached.newsletter_date if cached else None,
            ),
        )

    if not content:
        raise ToolError(
            f"Could not retrieve content for {url}. "
            "The article may be blocked or the auth state may need refreshing."
        )

    return content[:_MAX_ARTICLE_CHARS]


@function_tool()
async def index_medium_article(context: RunContext, url: str) -> str:
    """Add a Medium article to the searchable knowledge base (vector store).

    IMPORTANT: This tool ONLY works for Medium articles that have already been
    read with read_medium_article. Do NOT call it for The Batch or Boring Cash Cow
    content.

    Call this ONLY after the user explicitly confirms they want to save it
    when you asked them. Never call without asking first.

    Args:
        url: The Medium article URL, exactly as shown in the newsletter listing.
    """
    loop = asyncio.get_event_loop()
    cached = await loop.run_in_executor(
        None, lambda: store.get_medium_article_by_url(url)
    )
    if not cached or not cached.raw_markdown:
        raise ToolError(f"Article not in local store: {url}. Read it first.")
    if cached.vector_status == "indexed":
        return f"Already indexed: {cached.title or url}"

    await loop.run_in_executor(
        None,
        lambda: vector_store.upsert_article(
            url=url,
            raw_markdown=cached.raw_markdown,
            metadata={
                "title": cached.title,
                "author": cached.author,
                "newsletter_date": cached.newsletter_date.isoformat()
                if cached.newsletter_date
                else "",
            },
        ),
    )
    await loop.run_in_executor(
        None, lambda: store.set_medium_vector_status(url, "indexed")
    )
    return f"Indexed: {cached.title or url}"


# TODO: perhaps separate tool for article and conversations
@function_tool()
async def recall(context: RunContext, query: str) -> str:
    """Search past indexed articles AND past voice conversations.

    IMPORTANT: This only searches content that has been explicitly indexed
    (via index_medium_article). Articles that were merely read but not indexed
    will NOT appear in results. If the user asks about
    something discussed earlier in this session, use your conversation context
    instead.

    Call this when the user asks what they have read about a topic, wants
    to recall a past article, asks about a previous conversation, or asks a
    question that might be answered by previously indexed content or discussion.

    Args:
        query: A natural-language description of what to search for.
    """
    loop = asyncio.get_event_loop()
    article_results = await loop.run_in_executor(
        None,
        lambda: vector_store.search(query, n_results=5),
    )
    conversation_results = await loop.run_in_executor(
        None,
        lambda: vector_store.search_conversations(query, n_results=3),
    )

    all_results = sorted(
        article_results + conversation_results, key=lambda r: r.distance
    )

    if not all_results:
        return "No relevant articles or past conversations found."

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
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None,
        lambda: _set_preference(key, value),
    )
    return f"Preference saved: {key} = {value}"
