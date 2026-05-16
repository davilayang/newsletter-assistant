# agent/subscriptions package
# Source-aware subscription helpers used by the voice-agent tools layer.
#
# Submodules:
#   registry      — SUBSCRIPTIONS, SUBSCRIPTION_NAMES
#   from_email    — Gmail-backed sources (email_listing + email_content)
#   from_rss      — RSS-backed podcast sources
#   from_youtube  — YouTube playlist sources

from agent.subscriptions._identity import make_subscription_content_id
from agent.subscriptions.from_email import fetch_email_subscription
from agent.subscriptions.from_rss import fetch_rss_subscription
from agent.subscriptions.from_youtube import fetch_youtube_subscription
from agent.subscriptions.registry import SUBSCRIPTION_NAMES, SUBSCRIPTIONS

__all__ = [
    "SUBSCRIPTIONS",
    "SUBSCRIPTION_NAMES",
    "fetch_email_subscription",
    "fetch_rss_subscription",
    "fetch_youtube_subscription",
    "make_subscription_content_id",
]
