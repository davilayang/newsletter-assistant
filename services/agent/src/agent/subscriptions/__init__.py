# agent/subscriptions package
# Source-aware subscription helpers used by the voice-agent tools layer.
# Exposes the per-source `fetch_*_subscription` entry points, the registry
# constants, and `make_subscription_content_id` (the cross-module helper
# every caller needs to derive a content_id consistently).
#
# Submodules:
#   registry       — SUBSCRIPTIONS, SUBSCRIPTION_NAMES
#   _identity      — make_subscription_content_id (private; reach it via
#                    the package facade, not directly)
#   from_email     — Gmail-backed sources (email_listing + email_content)
#   from_rss       — RSS-backed podcast sources
#   from_youtube   — YouTube playlist sources
#   from_kp_queue  — kp Notion Queue listing + Consumed write-back. The
#                    queue.db cache lives in knowledge.fetcher.kp_queue and
#                    flows through the standard fetch_and_cache tier chain
#                    (tier name `kp_queue_cache`).

from agent.subscriptions._identity import make_subscription_content_id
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
    "make_subscription_content_id",
]
