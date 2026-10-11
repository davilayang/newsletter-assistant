# tools/__init__.py
# Re-exports all function tools registered with the voice agent.
"""
Available Tools:

  - list_subscription_sources — list all configured subscriptions (metadata)
  - fetch_subscription        — get the latest from a subscription (listing or content)
  - fetch_subscription_item   — fetch one URL from a fetch_subscription listing
  - fetch_user_content        — fetch content from any user URL (article, podcast, YouTube)
  - resume_last_piece         — reopen the piece the session-start greeting offered
  - get_user_context          — look up the user's own Notion page about a project they name
  - ask_about_content         — answer follow-up questions about a fetched item
  - save_note                 — append a note about an article to today's notes file
  - save_brief                — save an unresolved question as an exit-ramp brief
  - recall                    — search indexed articles and past conversations
  - update_profile            — add/update/remove user profile facts
"""

from .coaching import start_apply_coaching
from .content import ask_about_content, fetch_user_content, resume_last_piece
from .knowledge import recall, save_brief, save_note
from .profile import update_profile
from .subscriptions import (
    fetch_subscription,
    fetch_subscription_item,
    list_subscription_sources,
)
from .user_context import get_user_context

__all__ = [
    "list_subscription_sources",
    "fetch_subscription",
    "fetch_subscription_item",
    "fetch_user_content",
    "ask_about_content",
    "resume_last_piece",
    "get_user_context",
    "save_note",
    "save_brief",
    "recall",
    "update_profile",
    "start_apply_coaching",
]
