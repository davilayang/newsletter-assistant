# agent/newsletters package
# Source-aware newsletter helpers. Re-exports the public API used by the
# voice-agent tools layer so callers can keep writing `from agent import
# newsletters` and `newsletters.list_emails(...)` etc.
#
# Submodules:
#   registry        — config loading, SUBSCRIPTIONS, resolve, SUBSCRIPTION_NAMES
#   from_email    — Gmail-backed list_emails / fetch_email_content
#   from_rss  — RSS-backed list_podcast_episodes / fetch_podcast_issue

from agent.subscriptions.from_email import (
    fetch_email_content,
    list_emails,
)
from agent.subscriptions.from_rss import (
    fetch_podcast_issue,
    list_podcast_episodes,
)
from agent.subscriptions.registry import (
    SUBSCRIPTION_NAMES,
    SUBSCRIPTIONS,
    resolve,
)

__all__ = [
    "SUBSCRIPTIONS",
    "SUBSCRIPTION_NAMES",
    "resolve",
    "list_emails",
    "fetch_email_content",
    "list_podcast_episodes",
    "fetch_podcast_issue",
]
