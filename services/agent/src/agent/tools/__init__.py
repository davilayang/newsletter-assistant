# tools/__init__.py
# Re-exports all function tools registered with the voice agent.
"""
Available Tools:

  - list_subscription_sources — list all configured subscriptions (metadata)
  - fetch_subscription        — get the latest from a subscription (listing or content)
  - fetch_subscription_item                — fetch one URL from a fetch_subscription listing
  - fetch_user_content        — fetch content from any user URL (article, podcast, YouTube)
  - ask_about_content         — answer follow-up questions about a fetched item
  - save_note                 — append a note about an article to today's notes file
  - index_content             — add fetched content to the vector knowledge base
  - recall                    — search indexed articles and past conversations
  - update_profile            — add/update/remove user profile facts

Takeaways from past iterations:
  - Tool naming should be as precise as possible, using the right verb.
  - Multiple simple tools beats one complex tool — but excess indirection
    (list → fetch → drill) costs voice latency. fetch_subscription collapses
    the old list+fetch dance for the dominant "give me the latest" query.
  - Starting with the same verb (fetch) helps group related tools.
"""

from .articles import ask_about_content, fetch_user_content
from .knowledge import index_content, recall, save_note
from .profile import update_profile
from .subscriptions import (
    fetch_subscription,
    fetch_subscription_item,
    list_subscription_sources,
)

__all__ = [
    "list_subscription_sources",
    "fetch_subscription",
    "fetch_subscription_item",
    "fetch_user_content",
    "ask_about_content",
    "save_note",
    "index_content",
    "recall",
    "update_profile",
]
