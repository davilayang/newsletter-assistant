# tools/__init__.py
# Re-exports all function tools for backward-compatible imports.
"""
Available Tools:

  - list_newsletters      — list Gmail newsletter emails by source, date, subject
  - fetch_newsletter      — fetch and parse a newsletter email by message ID
  - fetch_listing_article — fetch full article content from a newsletter listing URL
  - read_user_article     — fetch full content of any URL the user provides directly
  - save_note             — append a note about an article to today's notes file
  - index_content         — add fetched content to the vector knowledge base
  - recall                — search indexed articles and past conversations
  - set_preference        — persist a standing user instruction for future sessions
  - deep_think            — delegate complex reasoning to Claude Code CLI backend
  - cancel_deep_analysis  — cancel a running deep analysis

Takeaway:
  - Tool naming should be as precise as possible, using the right verb.
  - Multiple simple tools is preferred over one complex tool
  - Starting with the same verb (fetch) helps group them
  - Semantic bias existed, full_content might make LLM wants
"""

from .articles import read_user_article
from .knowledge import index_content, recall, save_note
from .newsletters import fetch_listing_article, fetch_newsletter, list_newsletters
from .preferences import set_preference
from .reasoning import cancel_deep_analysis, deep_think

__all__ = [
    "list_newsletters",
    "fetch_newsletter",
    "fetch_listing_article",
    "read_user_article",
    "save_note",
    "index_content",
    "recall",
    "set_preference",
    "deep_think",
    "cancel_deep_analysis",
]
