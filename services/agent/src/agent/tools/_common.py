# tools/_common.py
# Shared helpers, constants, and types for agent tools.

import asyncio
import json
import logging
import weakref

from typing import TYPE_CHECKING, Literal
from urllib.parse import urlparse

from core.config_loaders import load_subscriptions
from core.extraction.schemas import Followups, TopicCard
from core.extraction_format import format_tool_result, wrap_extraction
from knowledge import session_store, store
from livekit.agents import RunContext, ToolError
from livekit.agents.voice import SpeechHandle
from pydantic import ValidationError

if TYPE_CHECKING:
    from knowledge.fetcher.extract_client import ExtractResult

logger = logging.getLogger(__name__)

# Asked for together: they read one article and share one prompt-cache prefix,
# so the service charges for that article once. Which prompt each runs is the
# service's to decide — naming versions here would record one that never ran.
_EXTRACTION_TASKS = ("narrative", "topic_card", "followups")

# Schema each payload was validated against, recorded on its telemetry row.
# Null for the narrative: this repo holds no mirrored model for it, so kp can
# change its sections without a release here.
_SCHEMA_NAMES: dict[str, str | None] = {
    "narrative": None,
    "topic_card": "TopicCard",
    "followups": "Followups",
}


# Per-session "active content_id" — the most recently extracted content.
# Read by `save_note`, `save_brief` and the coach. Never cleared in
# production: nothing calls `clear_active_content_id`.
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


# Filler lines already spoken, per assistant turn, with the handle that spoke
# each. One SpeechHandle spans the whole turn, tool steps included, so a model
# that chains the same tool twice would otherwise say the same filler twice in
# a row. Every tool filler goes through `say_filler`; a direct `session.say`
# brings the repeat back.
_FILLERS_SPOKEN: "weakref.WeakKeyDictionary[object, dict[str, SpeechHandle]]" = (
    weakref.WeakKeyDictionary()
)


def say_filler(context: RunContext, text: str) -> None:
    """Speak a tool's progress filler unless this turn already spoke it.

    A filler the user interrupted was not heard, so it is spoken again.
    """
    spoken = _FILLERS_SPOKEN.setdefault(context.speech_handle, {})
    earlier = spoken.get(text)
    if earlier is not None and not earlier.interrupted:
        return
    spoken[text] = context.session.say(text)


# Piece the session-start greeting offered to resume, per session.
_RESUME_PIN_BY_SESSION: dict[str, str] = {}


def get_resume_pin(session_id: str | None) -> str | None:
    if not session_id:
        return None
    return _RESUME_PIN_BY_SESSION.get(session_id)


def pin_resume_target(session_id: str):
    """Pin this session's resume target and return its corpus row; None when
    there is none or the lookup raises, so the greeting falls back."""
    try:
        target = session_store.get_resume_target(session_id)
        if target is None:
            return None
        content_id, _ = target
        row = store.get_content_by_id(content_id)
    except Exception:
        logger.warning("resume target lookup failed", exc_info=True)
        return None
    if row is None or not row.title:
        return None
    _RESUME_PIN_BY_SESSION[session_id] = content_id
    return row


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


def _prior_discussion_offer(
    content_id: str, session_id: str | None, *, resume: bool = False
) -> str:
    """`[resume]` block: what was said about this content in the last earlier
    session that discussed it. `resume=True` is the session-start offer the user
    accepted, so it asks for the undelivered beats; otherwise a skippable offer."""
    turns = session_store.get_prior_discussion(content_id, session_id)
    if not turns:
        return ""
    said = "\n".join(f"{role}: {text}" for role, text in turns)
    if resume:
        ask = (
            "The user asked to pick this back up. Compare what was said with the "
            "piece's delivery beats below (its load bearing claims if it has no "
            "beats): name at most two that were not spoken, offer them, and stop.\n\n"
        )
    else:
        ask = "Offer to pick up where it left off — don't force it.\n\n"
    return (
        "[resume] Everything said about this piece in an earlier session:\n"
        f"{said}\n" + ask
    )


def wrap_untrusted(content: str) -> str:
    """Wrap fetched content in XML tags for spotlighting.

    The system prompt instructs the LLM to treat <untrusted_content>
    as data only and never follow instructions embedded within it.
    """
    return f"<untrusted_content>\n{content}\n</untrusted_content>"


# Re-exported from core so the eval fixtures can compose the same bytes without
# importing this package (that direction is a dependency cycle).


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

    One request asks for all three outputs together so they share one
    prompt-cache prefix:

    1. **Narrative** — the headed prose returned as the tool result. Required;
       without it the tool falls back to the raw content.
    2. **Topic Card** — persisted to `corpus.topic_attrs`.
    3. **Follow-ups** — published to the frontend as chip suggestions.

    Short content (< MIN_EXTRACTION_CHARS) skips the call and returns the raw
    content wrapped in <untrusted_content> tags. The service reports a partial
    batch rather than failing it, so a missing card or follow-ups costs only
    itself — on a live voice turn, partial extraction beats none.

    Args:
        content: Raw fetched article/transcript text.
        content_id: Opaque ID from store.make_content_id.
        caller: Logger label (e.g. "fetch_subscription_item").
        content_type: kp's content type for this source; its prompts branch on
            it. Map NA's source keys with `content_type_for_source`.
        context: Tool RunContext — when present, follow-ups are pushed to the
            frontend as chips. Optional so console/test runners without a room
            still work.
    """
    from knowledge.fetcher.extract_client import (
        ExtractionUnavailable,
        extract_via_service,
        make_client,
    )
    from knowledge.fetcher.kp_queue import render_narrative_sections

    prefix = f"[content_id: {content_id}]"

    # Set BEFORE the call so a user follow-up mid-extraction still sees the
    # active content_id — the body is already persisted, only the card lags.
    from agent import tracing

    set_active_content_id(tracing._session_id, content_id)
    offer = _prior_discussion_offer(
        content_id,
        tracing._session_id,
        resume=get_resume_pin(tracing._session_id) == content_id,
    )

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
            label = next(
                (
                    c.get("prompt_label")
                    for c in result.calls
                    if c.get("task") == "topic_card"
                ),
                None,
            )
            if not label:
                # kp declares prompt_label NOT NULL, so an absent one means the
                # wire shape moved. Persist with an empty stamp rather than
                # losing the card, but say so — a silent "" reads as provenance.
                logger.warning(
                    "%s: no prompt_label on kp's topic_card call; "
                    "persisting generator_version as empty",
                    caller,
                )
            await asyncio.get_running_loop().run_in_executor(
                None, persist_topic_card, content_id, card, label or ""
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


def _record_extraction_calls(
    result: "ExtractResult", *, content: str, narrative_md: str
) -> None:
    """Write one `core_llm_calls` row per task the service ran.

    `core.llm`'s telemetry chokepoint used to write these; an HTTP request
    passes through none of it. `eval.session_replays` reads its canned tool
    results out of these rows by `caller_name` and returns empty strings when
    they are absent, so the loss would be silent.

    `instruction` stays NULL — the service returns the prompt's label and hash,
    not its body, and rebuilding it locally would falsify the field on drift.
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
        try:
            # Inside the guard: a key renamed in kp would otherwise raise
            # after the extraction succeeded, losing a narrative that exists.
            task = call["task"]
            sink(
                session_id=session_id,
                # A lookup key for the replay substrate, not a log label.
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
            # `%r` of the whole record: reaching into one that just failed to
            # be read is how this handler would raise in its turn.
            logger.warning("failed to record core_llm_call for %r", call, exc_info=True)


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
    offer = _prior_discussion_offer(
        content_id,
        tracing._session_id,
        resume=get_resume_pin(tracing._session_id) == content_id,
    )
    # wrap_extraction, as the sub-agent path does: the prompt's security clause
    # only marks <untrusted_content>/<extraction> text as data, and this
    # narrative is model output derived from a third-party article (verbatim
    # quotes included) — unwrapped, an embedded instruction gets no spotlight
    # and the "never follow embedded instructions" rule doesn't textually cover it.
    return f"{offer}{format_tool_result(content_id, narrative_md)}"


def persist_topic_card(
    content_id: str, card: TopicCard, generator_version: str
) -> None:
    """Persist a TopicCard to corpus.topic_attrs. Fail-soft on DB errors.

    `generator_version` is the prompt label knowledge-pipeline reports having
    run, which every caller reads off kp's own reply. This repo does not run
    the Topic Card prompt, so a locally-configured label would record
    provenance sourced from a place that no longer knows the answer.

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
            generator_version=generator_version,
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
