# agent/subscriptions package
# Source-aware subscription helpers used by the voice-agent tools layer.
#
# Submodules:
#   registry      — SUBSCRIPTIONS, SUBSCRIPTION_NAMES, resolve()
#   from_email    — Gmail-backed sources (listing_based + content_email)
#   from_rss      — RSS-backed podcast sources

from agent.subscriptions.from_email import fetch_email_subscription
from agent.subscriptions.from_rss import (
    fetch_episode_and_cache,
    fetch_rss_subscription,
)
from agent.subscriptions.from_youtube import fetch_youtube_subscription
from agent.subscriptions.registry import (
    SUBSCRIPTION_NAMES,
    SUBSCRIPTIONS,
    resolve,
)

__all__ = [
    "SUBSCRIPTIONS",
    "SUBSCRIPTION_NAMES",
    "resolve",
    "fetch_email_subscription",
    "fetch_rss_subscription",
    "fetch_youtube_subscription",
    "fetch_episode_and_cache",
]
