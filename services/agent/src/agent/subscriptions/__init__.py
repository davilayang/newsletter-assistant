# agent/subscriptions package
# Source-aware subscription helpers used by the voice-agent tools layer.
#
# Submodules:
#   registry       — SUBSCRIPTIONS, SUBSCRIPTION_NAMES
#   from_email     — Gmail-backed sources (email_listing + email_content)
#   from_rss       — RSS-backed podcast sources
#   from_youtube   — YouTube playlist sources
#   from_kp_queue  — kp Notion Queue listing + local queue.db cache tier

from agent.subscriptions._identity import make_subscription_content_id
from agent.subscriptions.from_email import fetch_email_subscription
from agent.subscriptions.from_kp_queue import (
    fetch_kp_queue_subscription,
    lookup_notion_page_id_for_url,
    mark_consumed,
    try_load_cached_extraction,
)
from agent.subscriptions.from_rss import fetch_rss_subscription
from agent.subscriptions.from_youtube import fetch_youtube_subscription
from agent.subscriptions.registry import SUBSCRIPTION_NAMES, SUBSCRIPTIONS

__all__ = [
    "SUBSCRIPTIONS",
    "SUBSCRIPTION_NAMES",
    "fetch_email_subscription",
    "fetch_kp_queue_subscription",
    "fetch_rss_subscription",
    "fetch_youtube_subscription",
    "lookup_notion_page_id_for_url",
    "make_subscription_content_id",
    "mark_consumed",
    "try_load_cached_extraction",
]

# FIXME: only expose the fetch methods
