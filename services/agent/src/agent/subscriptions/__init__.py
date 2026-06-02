# agent/subscriptions package
# Source-aware subscription helpers used by the voice-agent tools layer.
# The package facade re-exports only the per-source `fetch_*_subscription`
# entry points plus the registry constants. Internal helpers
# (`make_subscription_content_id`, `mark_consumed`,
# `lookup_notion_page_id`) live on their source submodules and callers
# import them directly — keeps the facade narrow and a single source of
# truth per helper.
#
# Submodules:
#   registry       — SUBSCRIPTIONS, SUBSCRIPTION_NAMES
#   _identity      — make_subscription_content_id
#   from_email     — Gmail-backed sources (email_listing + email_content)
#   from_rss       — RSS-backed podcast sources
#   from_youtube   — YouTube playlist sources
#   from_kp_queue  — kp Notion Queue listing + Consumed write-back. The
#                    queue.db cache lives in knowledge.fetcher.kp_queue and
#                    flows through the standard fetch_and_cache tier chain
#                    (tier name `kp_queue_cache`).

from agent.subscriptions.from_email import fetch_email_subscription
from agent.subscriptions.from_kp_queue import fetch_kp_queue_subscription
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
]
