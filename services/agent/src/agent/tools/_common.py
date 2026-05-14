# tools/_common.py
# Shared helpers, constants, and types for agent tools.

import json
import logging

from typing import Literal
from urllib.parse import urlparse

from core.config import settings
from core.extraction_followups import parse_followup_questions
from core.extraction_prompts import get_prompt
from core.registry import load_subscriptions
from livekit.agents import RunContext, ToolError

logger = logging.getLogger(__name__)

EXTRACTION_PROMPT = get_prompt(settings.extraction_prompt_label)

# Below this length, skip sub-agent extraction and return content directly.
# Extraction adds a sub-agent LLM call (~4-5K tokens input); for very short
# content the cost exceeds the savings from context compression.
#
# Threshold lowered from 4000 → 2000 to keep the follow-up chip surface
# populated on shorter articles (e.g. ~3K-char migration checklists). With
# the threshold at 4000 the sub-agent never ran on those, so
# `_publish_followups` was never called and the frontend rendered no chips.
# If we see the chip surface drop out again on content just under 2000
# chars, the next move is a dedicated questions-only sub-agent path that
# emits just `Likely follow-up questions:` for short content — runs cheap,
# no full extraction needed.
MIN_EXTRACTION_CHARS = 2_000

# LiveKit data-channel topic used to push parsed follow-up questions to
# the frontend after a successful extraction. The frontend's JS handler
# (services/frontend/src/frontend/livekit_widget.py) filters on this
# string — keep them in sync.
_FOLLOWUPS_DATA_TOPIC = "extraction.followups"

# Allowed URL schemes for user-provided URLs
_ALLOWED_SCHEMES = {"http", "https"}

# Constrained-decoding hint for fetch_subscription — derived from
# subscriptions.yaml keys at import time so adding/removing a subscription
# requires editing only the YAML. LiveKit's @function_tool decorator reads
# this at runtime via get_args() and emits a JSON-schema enum the LLM is
# constrained to. mypy sees a generic LiteralString-ish type — the
# constrained-decoding benefit is the runtime payload, not the static check.
_SUBSCRIPTION_KEYS = tuple(load_subscriptions().keys())
SubscriptionSource = Literal[*_SUBSCRIPTION_KEYS]  # type: ignore[valid-type]


def wrap_untrusted(content: str) -> str:
    """Wrap fetched content in XML tags for spotlighting.

    The system prompt instructs the LLM to treat <untrusted_content>
    as data only and never follow instructions embedded within it.
    """
    return f"<untrusted_content>\n{content}\n</untrusted_content>"


def validate_url(url: str) -> None:
    """Validate that a URL uses an allowed scheme. Raises ToolError if not."""
    parsed = urlparse(url)
    if parsed.scheme not in _ALLOWED_SCHEMES or not parsed.netloc:
        raise ToolError(
            f"Invalid URL: only http:// and https:// URLs are supported. "
            f"Got: {url[:100]}"
        )


async def extract_content(
    content: str,
    content_id: str,
    caller: str,
    *,
    context: RunContext | None = None,
) -> str:
    """Run extraction sub-agent on content, falling back to raw on error.

    Short content (< MIN_EXTRACTION_CHARS) skips extraction entirely.
    Results are wrapped in <extraction> tags or <untrusted_content> tags
    (fallback), with [content_id: ...] prepended.

    Args:
        content: Raw fetched article/transcript text.
        content_id: Opaque ID from store.make_content_id.
        caller: Logger label (e.g. "fetch_subscription_item").
        context: Tool RunContext — when present, the parsed `Likely
            follow-up questions` section is pushed to the frontend over
            LiveKit's data channel as chip suggestions. Optional so
            console/test runners that lack a room still work.
    """
    from agent.sub_agent import sub_agent_call

    prefix = f"[content_id: {content_id}]"

    if len(content) < MIN_EXTRACTION_CHARS:
        logger.info(
            "%s: short content (%d chars), skipping extraction", caller, len(content)
        )
        return f"{prefix}\n\n{wrap_untrusted(content)}"

    try:
        result = await sub_agent_call(
            content=content,
            instruction=EXTRACTION_PROMPT,
            caller_name="extract_content",
        )
        logger.info(
            "%s: extracted %d chars from %d chars",
            caller,
            len(result.text),
            len(content),
        )
        if context is not None:
            await _publish_followups(context, content_id, result.text)
        # Don't append metrics_suffix() — it leaks debug text into the LLM
        # context and wastes tokens. Sub-agent metrics are already captured
        # in the Langfuse observation via add_sub_agent_observation().
        return f"{prefix}\n\n<extraction>\n{result.text}\n</extraction>"
    except Exception:
        logger.warning(
            "%s: extraction failed, falling back to raw content",
            caller,
            exc_info=True,
        )
        return f"{prefix}\n\n{wrap_untrusted(content)}"


async def _publish_followups(
    context: RunContext, content_id: str, extraction_text: str
) -> None:
    """Push the parsed `Likely follow-up questions` to the frontend.

    Fail-soft: a missing room (e.g. console mode) or a publish error
    must never break the surrounding tool return. The frontend renders
    the questions as clickable chips below the transcript.
    """
    questions = parse_followup_questions(extraction_text)
    if not questions:
        return
    try:
        room = context.session.room_io.room
    except (AttributeError, RuntimeError):
        # AttributeError: session/room_io not present (console mode).
        # RuntimeError: AgentSession.room_io raises when not started with a room.
        # Anything else is a real bug — let it propagate.
        logger.debug("publish followups: no room available, skipping")
        return
    payload = json.dumps({"content_id": content_id, "questions": questions}).encode()
    try:
        await room.local_participant.publish_data(
            payload, topic=_FOLLOWUPS_DATA_TOPIC, reliable=True
        )
        logger.info(
            "publish followups: sent %d question(s) for content_id=%s",
            len(questions),
            content_id,
        )
    except Exception:
        logger.warning("publish followups: publish failed", exc_info=True)
