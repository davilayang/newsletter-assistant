# tools/__init__.py
# Re-exports all function tools for backward-compatible imports.
"""
Available Tools:

  - list_newsletters      — list Gmail newsletter emails by source, date, subject
  - fetch_newsletter      — fetch and parse a newsletter email by message ID
  - fetch_listing_article — fetch full article content from a newsletter listing URL
  - fetch_user_content     — fetch content from any user URL (article, podcast, YouTube)
  - save_note             — append a note about an article to today's notes file
  - index_content         — add fetched content to the vector knowledge base
  - recall                — search indexed articles and past conversations
  - update_profile        — add/update/remove user profile facts (role, project, expertise, etc.)
Takeaway:
  - Tool naming should be as precise as possible, using the right verb.
  - Multiple simple tools is preferred over one complex tool
  - Starting with the same verb (fetch) helps group them
  - Semantic bias existed, full_content might make LLM wants
"""

from .articles import ask_about_content, fetch_user_content
from .knowledge import index_content, recall, save_note
from .profile import update_profile
from .subscriptions import fetch_listing_article, fetch_newsletter, list_newsletters

__all__ = [
    "list_newsletters",
    "fetch_newsletter",
    "fetch_listing_article",
    "fetch_user_content",
    "ask_about_content",
    "save_note",
    "index_content",
    "recall",
    "update_profile",
]
