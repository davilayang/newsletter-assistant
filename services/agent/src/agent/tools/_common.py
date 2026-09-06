# tools/_common.py
# Shared helpers, constants, and types for agent tools.

import asyncio
import json
import logging

from typing import Literal
from urllib.parse import urlparse

from core.config import settings
from core.config_loaders import load_subscriptions
from core.extraction.schemas import Followups, TopicCard
from knowledge import session_store
from livekit.agents import RunContext, ToolError
from pydantic import ValidationError

logger = logging.getLogger(__name__)

# Asked for together: they read one article and share one prompt-cache prefix,
# so the service can charge for that article once. Which prompt each task runs
# is the service's to decide — naming versions here as well would let this repo
# record one that never ran.
_EXTRACTION_TASKS = ("narrative", "topic_card", "followups")

# The model each payload was validated against, recorded on its telemetry row.
# Null for the narrative: the agent reads it as prose and this repo deliberately
# holds no mirrored model for it, so its sections can change without a release
# here.
_SCHEMA_NAMES: dict[str, str | None] = {
    "narrative": None,
    "topic_card": "TopicCard",
    "followups": "Followups",
}


# Per-session "active content_id" — the most recently extracted content.
# Read by `inject_per_turn` to look up the prepared Topic Card for the
# current voice turn (plan: thinking-partner front door, Phase 2).
# Module-level dict keyed by session_id; small for a single user, evicted
# when the session ends (see `clear_active_content_id`). Bypasses needing
# to thread a content_id through Agent instance state — the fetch tool
# sets it via `tracing._session_id`, the per-turn injection reads via the
# Agent's `_session_id`.
_ACTIVE_CONTENT_ID_BY_SESSION: dict[str, str] = {}


def set_active_content_id(session_id: str | None, content_id: str) -> None:
    if not session_id:
        return
    _ACTIVE_CONTENT_ID_BY_SESSION[session_id] = content_id


def get_active_content_id(session_id: str | None) -> str | None:
    if not session_id:
        return None
    return _ACTIVE_CONTENT_ID_BY_SESSION.get(session_id)


def clear_active_content_id(session_id: str | None) -> None:
    if session_id:
        _ACTIVE_CONTENT_ID_BY_SESSION.pop(session_id, None)


# Below this length, skip extraction (also suppresses chip emission).
# If chips go missing on content <2000 chars, add a questions-only sub-agent path.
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


def _prior_discussion_offer(content_id: str, session_id: str | None) -> str:
    """Resume block from the tail of a prior session's talk about this content."""
    turns = session_store.get_prior_discussion(content_id, session_id)
    if not turns:
        return ""
    tail = "\n".join(f"{role}: {text}" for role, text in turns)
    return (
        "[resume] You discussed this in an earlier session that ended "
        "mid-conversation. The tail of it:\n"
        f"{tail}\n"
        "Offer to pick up where it left off — don't force it.\n\n"
    )


def wrap_untrusted(content: str) -> str:
    """Wrap fetched content in XML tags for spotlighting.

    The system prompt instructs the LLM to treat <untrusted_content>
    as data only and never follow instructions embedded within it.
    """
    return f"<untrusted_content>\n{content}\n</untrusted_content>"


def wrap_extraction(narrative: str) -> str:
    """Wrap an extraction narrative in the same untrusted-boundary markers.

    The narrative is model-generated from outside text, so it inherits the
    article's untrusted status. Single writer for the `<extraction>` join, so
    the boundary is testable in one place rather than inline in a return.
    """
    return f"<extraction>\n{narrative}\n</extraction>"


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
    content_type: str = "article",
    context: RunContext | None = None,
) -> str:
    """Extract one piece of content through knowledge-pipeline's service.

    One request asks for the narrative, topic card and follow-ups together. They
    read the same article and share one prompt-cache prefix, so the service runs
    them in an order that pays for that article once; splitting them across
    requests would not.

    1. **Narrative** — rendered to the headed prose returned to the voice agent
       as the tool result. Required: without it there is nothing to say, and the
       tool falls back to the raw content.
    2. **Topic Card** — persisted to `corpus.topic_attrs` via `persist_topic_card`.
    3. **Follow-ups** — published to the frontend as chip suggestions.

    Short content (< MIN_EXTRACTION_CHARS) skips the call and returns the raw
    content wrapped in <untrusted_content> tags.

    Failure handling is unchanged in effect and simpler in mechanism. The
    service reports a partial batch rather than failing it, so topic card and
    follow-ups can each be absent without touching the other or the narrative.
    A live voice turn is exactly where partial extraction beats none.

    Args:
        content: Raw fetched article/transcript text.
        content_id: Opaque ID from store.make_content_id.
        caller: Logger label (e.g. "fetch_subscription_item").
        content_type: kp's content type for this source, which its prompts
            branch on — a transcript asked for as an article is read as prose.
            Use `content_type_for_source` to map one of NA's source keys.
        context: Tool RunContext — when present, follow-up questions are
            pushed to the frontend over LiveKit's data channel as chip
            suggestions. Optional so console/test runners that lack a room
            still work.
    """
    from knowledge.fetcher.extract_client import (
        ExtractionUnavailable,
        extract_via_service,
        make_client,
    )
    from knowledge.fetcher.kp_queue import render_narrative_sections

    prefix = f"[content_id: {content_id}]"

    # Set BEFORE the call so an immediate user follow-up mid-extraction still
    # sees the active content_id (content_md is already persisted by the
    # upstream fetcher; only the Topic Card lags).
    from agent import tracing

    set_active_content_id(tracing._session_id, content_id)
    offer = _prior_discussion_offer(content_id, tracing._session_id)

    if len(content) < MIN_EXTRACTION_CHARS:
        logger.info(
            "%s: short content (%d chars), skipping extraction", caller, len(content)
        )
        return offer + f"{prefix}\n\n{wrap_untrusted(content)}"

    try:
        async with make_client() as client:
            result = await extract_via_service(
                client,
                content=content,
                content_type=content_type,
                tasks=list(_EXTRACTION_TASKS),
            )
    except ExtractionUnavailable:
        logger.warning(
            "%s: extraction service unavailable, falling back to raw content",
            caller,
            exc_info=True,
        )
        return offer + f"{prefix}\n\n{wrap_untrusted(content)}"

    narrative_md = ""
    if "narrative" in result.payloads:
        narrative_md = render_narrative_sections(result.payloads["narrative"])
    _record_extraction_calls(result, content=content, narrative_md=narrative_md)

    if not narrative_md:
        logger.warning(
            "%s: no usable narrative (%s), falling back to raw content",
            caller,
            result.failures.get("narrative", "unreadable sections"),
        )
        return offer + f"{prefix}\n\n{wrap_untrusted(content)}"

    if "topic_card" in result.payloads:
        try:
            card = TopicCard.model_validate(result.payloads["topic_card"])
        except ValidationError:
            logger.warning("%s: topic_card failed validation", caller, exc_info=True)
        else:
            await asyncio.get_running_loop().run_in_executor(
                None, persist_topic_card, content_id, card
            )
    else:
        logger.warning(
            "%s: topic_card missing (%s); skipping topic_attrs persistence",
            caller,
            result.failures.get("topic_card", "no result"),
        )

    if "followups" in result.payloads and context is not None:
        try:
            followups = Followups.model_validate(result.payloads["followups"])
        except ValidationError:
            logger.warning("%s: followups failed validation", caller, exc_info=True)
        else:
            spawn_publish_followups(context, content_id, followups.questions)
    elif "followups" not in result.payloads:
        logger.warning(
            "%s: followups missing (%s); skipping chip publish",
            caller,
            result.failures.get("followups", "no result"),
        )

    logger.info(
        "%s: extracted %d narrative chars from %d input chars (service, cache hits: %s)",
        caller,
        len(narrative_md),
        len(content),
        ", ".join(result.cache_hits) or "none",
    )
    return offer + f"{prefix}\n\n{wrap_extraction(narrative_md)}"


def _record_extraction_calls(result, *, content: str, narrative_md: str) -> None:
    """Write one `core_llm_calls` row per task the service ran.

    Not bookkeeping. These rows used to appear by themselves, because every
    extraction call went through `core.llm`, whose telemetry chokepoint wrote
    them. An HTTP request passes through none of that, and the session-replay
    eval reads its canned tool results out of exactly these rows by
    `caller_name` — so without this the replay substrate returns empty strings
    and reports nothing wrong. Silence is the failure mode, which is why it is
    written explicitly rather than relied upon.

    `instruction` stays NULL. The service returns the prompt's label and hash,
    not its body, and reconstructing the body from a local file would falsify
    the field the moment the two drift — which is the whole reason the service
    owns prompts now.
    """
    from core.llm import state as llm_state

    sink = llm_state.get_core_llm_call_sink()
    session_id = llm_state.get_session_id()
    if sink is None or not session_id:
        return
    outputs = {
        "narrative": narrative_md,
        "topic_card": _payload_json(result.payloads.get("topic_card")),
        "followups": _payload_json(result.payloads.get("followups")),
    }
    for call in result.calls:
        task = call["task"]
        try:
            sink(
                session_id=session_id,
                # The names the replay substrate looks these up by. They are a
                # lookup key in another package, not a log label.
                caller_name=f"extract_{task}",
                instruction=None,
                content=content,
                output=outputs.get(task, ""),
                model_label=call.get("model", ""),
                is_fallback=False,
                schema_name=_SCHEMA_NAMES.get(task),
                prompt_label=call.get("prompt_label"),
                duration_ms=call.get("duration_ms"),
                input_tokens=call.get("tokens_in"),
                output_tokens=call.get("tokens_out"),
                cached_tokens=call.get("cached_tokens"),
                generation_hash=call.get("prompt_sha256"),
            )
        except Exception:
            # Telemetry must never take down a voice turn.
            logger.warning("failed to record core_llm_call for %s", task, exc_info=True)


def _payload_json(payload: dict | None) -> str:
    return json.dumps(payload) if payload else ""


def open_precomputed_extraction(content_id: str, narrative_md: str) -> str:
    """Register a precomputed extraction the same way `extract_content` does.

    Some sources arrive with their extraction already written (today only
    `kp_queue`, surfacing knowledge-pipeline's three-call output), so the
    sub-agent extract is skipped — which used to skip two side effects every
    other fetch path performs: stamping the `[content_id: ...]` header the
    tool docstrings tell the model to read back, and marking the content open
    for the session.

    The second one bit in production: `start_apply_coaching` refuses with "No
    content is open yet" when `get_active_content_id` returns None, and all
    four calls ever made hit that refusal since kp_queue items are the
    majority of drilldowns. The resume offer was lost the same way.
    """
    from agent import tracing

    set_active_content_id(tracing._session_id, content_id)
    offer = _prior_discussion_offer(content_id, tracing._session_id)
    # wrap_extraction, as the sub-agent path does: the prompt's security clause
    # only marks <untrusted_content>/<extraction> text as data, and this
    # narrative is model output derived from a third-party article (verbatim
    # quotes included) — unwrapped, an embedded instruction gets no spotlight
    # and the "never follow embedded instructions" rule doesn't textually cover it.
    return f"{offer}[content_id: {content_id}]\n\n{wrap_extraction(narrative_md)}"


def persist_topic_card(content_id: str, card: TopicCard) -> None:
    """Persist a TopicCard to corpus.topic_attrs. Fail-soft on DB errors.

    Field-name remap at the boundary: pydantic's `extracted_title` becomes
    `title` in topic_attrs to preserve parity with v4 consumers
    (`composers.py:HOOK_ANCHOR_FALLBACKS`, replay session reader, plus the
    `contents.title` update inside `apply_topic_diff` itself). The pydantic
    schema keeps `extracted_title` for cross-repo parity with kp.
    """
    try:
        from knowledge import store as corpus

        card_dict: dict[str, str | list[str]] = card.model_dump(exclude_none=True)
        if "extracted_title" in card_dict:
            card_dict["title"] = card_dict.pop("extracted_title")
        # Re-read DB_PATH at call time so test monkeypatches reach this path
        # (default-bound function args capture the value at import).
        corpus.apply_topic_diff(
            content_id,
            card_dict,
            generator_version=settings.extraction_topic_card_prompt_label,
            db_path=corpus.DB_PATH,
        )
    except Exception:
        logger.warning(
            "persist topic card failed for content_id=%s", content_id, exc_info=True
        )


async def publish_followups(
    context: RunContext, content_id: str, questions: list[str]
) -> None:
    """Push follow-up questions to the frontend over LiveKit's data channel.

    Fail-soft: a missing room (e.g. console mode) or a publish error
    must never break the surrounding tool return. The frontend renders
    the questions as clickable chips below the transcript.
    """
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


# Strong refs to in-flight fire-and-forget publish tasks. asyncio holds only
# weak refs to tasks created via `create_task`, so without this set the GC
# can collect a task mid-await and silently drop the publish. The done
# callback discards on completion so the set stays bounded.
_BACKGROUND_PUBLISH_TASKS: set[asyncio.Task[None]] = set()


def spawn_publish_followups(
    context: RunContext, content_id: str, questions: list[str]
) -> None:
    """Fire `publish_followups` in the background — caller does not await.

    The LiveKit data-channel write sits between extraction completion and
    the fetch tool's return, which gates the main agent's next LLM stream
    and therefore TTS first-audio. `publish_followups` is fail-soft, so
    nothing in the surrounding flow cares about its result — spawning lets
    the tool return immediately.
    """
    task = asyncio.create_task(publish_followups(context, content_id, questions))
    _BACKGROUND_PUBLISH_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_PUBLISH_TASKS.discard)
