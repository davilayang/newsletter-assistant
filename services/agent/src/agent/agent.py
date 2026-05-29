# src/agent/agent.py
# LiveKit voice agent — agent definition and session wiring.

import asyncio
import hashlib
import logging
import uuid

from pathlib import Path
from textwrap import dedent
from typing import AsyncIterable, override

from core.config import settings
from core.prompts import get_prompt
from knowledge import session_store, user_store
from livekit import agents
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    ChatContext,
    JobContext,
    JobProcess,
    ModelSettings,
    StopResponse,
    room_io,
)
from livekit.plugins import groq, silero
from livekit.plugins.turn_detector.multilingual import MultilingualModel
from livekit.rtc import AudioFrame

from . import tracing
from .help import is_help_request, load_help
from .memory import build_chat_context, end_session_and_summarize, inject_per_turn
from .model_factory import build_agent_llm, build_agent_tts, model_config
from .speech import normalize_for_speech

logger = logging.getLogger(__name__)


from core.gmail.client import get_gmail_service

from .tools import (
    ask_about_content,
    fetch_subscription,
    fetch_subscription_item,
    fetch_user_content,
    list_subscription_sources,
    recall,
    save_note,
    update_profile,
)

_MAIN_AGENT_PROMPT_LABEL = settings.main_agent_prompt_label
_MAIN_AGENT_PROMPT_SOURCE = get_prompt("main_agent", _MAIN_AGENT_PROMPT_LABEL)

# Tools list for hash computation and agent init
_ALL_TOOLS = [
    list_subscription_sources,
    fetch_subscription,
    fetch_subscription_item,
    fetch_user_content,
    ask_about_content,
    save_note,
    recall,
    update_profile,
]


def _compute_prompt_n_docstrings_hash() -> str:
    """SHA256 of the main agent prompt template + all tool docstrings.

    Hashes the raw Jinja2 template source (before variable substitution)
    concatenated with every tool's __doc__ string. Any change to the system
    prompt text or a tool docstring produces a different hash.

    Stored in sessions.prompt_n_docstrings_hash so each session records
    which prompt configuration produced it, enabling before/after comparison
    when prompts or tool descriptions are modified.
    """
    parts = [_MAIN_AGENT_PROMPT_SOURCE]
    for tool in _ALL_TOOLS:
        parts.append(tool.__doc__ or "")
    return hashlib.sha256("".join(parts).encode()).hexdigest()[:16]


_PROMPT_HASH = _compute_prompt_n_docstrings_hash()

# Primary model label for fallback detection in metrics_collected handler
_primary_cfg = model_config.get("primary", {})
_PRIMARY_MODEL_LABEL = (
    f"{_primary_cfg.get('provider', 'unknown')}/{_primary_cfg.get('model', 'unknown')}"
)

logger.info(
    "Agent config — main_agent_prompt_label=%s, prompt_n_docstrings_hash=%s, primary_model=%s",
    _MAIN_AGENT_PROMPT_LABEL,
    _PROMPT_HASH,
    _PRIMARY_MODEL_LABEL,
)


async def _try_help_bypass(session: AgentSession, text: str, *, source: str) -> bool:
    """Emit pre-rendered help if `text` matches a /help trigger.

    Returns True if the bypass fired (caller must skip the normal LLM path:
    `raise StopResponse()` from on_user_turn_completed, or early `return`
    before generate_reply for text input). Returns False if the text is not
    a help trigger and normal handling should proceed.

    `source` is included in the log line to disambiguate the two entry points
    (voice STT vs text input) since LiveKit doesn't unify them.
    """
    if not is_help_request(text):
        return False
    logger.info("help bypass fired (%s): text=%r", source, text)
    try:
        await session.say(load_help()[0])
    except Exception:
        logger.warning("help bypass say() failed (%s)", source, exc_info=True)
    return True


async def _try_stop_bypass(session: AgentSession, text: str, *, source: str) -> bool:
    """Halt current speech + emit short ack if `text` matches a stop trigger.

    Returns True if the bypass fired (caller must skip the normal LLM path:
    `raise StopResponse()` from on_user_turn_completed, or early `return`
    before generate_reply for text input). Returns False if the text is not
    a stop trigger and normal handling should proceed.

    Interrupts current TTS first. The text-path entry already calls
    `sess.interrupt()` at function top, so the inner call here is a no-op
    there (RuntimeError caught); the voice path does NOT pre-interrupt, so
    the inner call is load-bearing for voice.

    `source` is included in the log line to disambiguate the two entry
    points (voice STT vs text input) since LiveKit doesn't unify them.
    """
    from .stop import is_stop_request, load_stop

    if not is_stop_request(text):
        return False
    logger.info("stop bypass fired (%s): text=%r", source, text)
    try:
        await session.interrupt()
    except RuntimeError:
        pass  # nothing to interrupt — that's fine
    try:
        ack, _ = load_stop()
        await session.say(ack)
    except Exception:
        logger.warning("stop bypass say() failed (%s)", source, exc_info=True)
    return True


class NewsletterAssistant(Agent):
    """The voice agent's per-session subclass of livekit.agents.Agent.

    Constructed once per voice session. Two responsibilities beyond the
    base ``Agent``:

    1. **Tool registration + system prompt.** Loads
       ``core.prompts.get_prompt("main_agent", <label>)`` at import time
       (label set by ``Settings.main_agent_prompt_label``), attaches the
       full ``_ALL_TOOLS`` list. The prompt is
       plain text (no Jinja); subscription metadata is exposed via the
       ``list_subscription_sources`` tool rather than inlined.
    2. **Per-turn lens injection.** Each user turn (voice or text) goes
       through ``inject_lens_for_turn`` which picks a personalisation lens,
       writes a system message into the chat context, and mirrors the
       activation into Langfuse. Fail-soft — a memory bug must never break
       the conversation.

    LiveKit pipeline hooks overridden here:
      - ``on_user_turn_completed``: voice (STT) entry point. Catches /help
        triggers before the LLM, then delegates to lens injection.
      - ``tts_node``: pre-TTS text normalisation (decimal numbers, common
        mispronunciations) via ``normalize_for_speech``.

    The text-input path (chat box) wires up separately in ``entrypoint``
    via ``room.register_text_stream_handler``; both paths share
    ``inject_lens_for_turn``.

    See: https://docs.livekit.io/agents/logic/nodes/
    """

    def __init__(
        self,
        chat_ctx: ChatContext | None = None,
        *,
        session_id: str | None = None,
    ) -> None:
        instructions = _MAIN_AGENT_PROMPT_SOURCE
        logger.debug(instructions)

        super().__init__(
            instructions=instructions,
            chat_ctx=chat_ctx,
            tools=_ALL_TOOLS,  # type: ignore[arg-type]
            allow_interruptions=True,
        )
        self._session_id = session_id
        self._turn_index = 0
        # TODO(Phase 1.5/2): populate from most-recent fetched-content title or
        # extracted user imperative. Phase 1 leaves it None; pick_lens then
        # falls through to default lens unless a trigger phrase fires.
        self._current_topic: str | None = None

    async def inject_response_policy_for_turn(
        self,
        chat_ctx: ChatContext,
        user_text: str,
        *,
        turn_index: int | None = None,
    ) -> None:
        """Classify intent → select policy → inject system note → log.

        Runs in parallel with the lens path during the comparison phase
        (see plan §"Roadmap 5 — Lens demotion"). Both methods are called
        by the turn-entry paths so `lens_log` and `policy_log` accumulate
        side-by-side; the comparison decides whether to demote the lens
        path. Fail-soft: a classifier / DB failure must never break the
        conversation.

        `turn_index` is passed by the caller so both lens and policy
        write the SAME value for the same turn — the dual-log join on
        (session_id, turn_index) is load-bearing for Roadmap 5. If
        omitted, falls back to `self._turn_index` for back-compat.
        """
        if self._session_id is None:
            return
        from core.prompts.assembly import compose_policy_injection
        from core.prompts.composers import select_response_policy
        from knowledge import store as raw_store
        from knowledge.session_store import append_policy_log
        from knowledge.user_store import get_profile_card

        from .memory.intent_classifier import classify_turn_intent
        from .tools._common import get_active_content_id

        effective_turn = turn_index if turn_index is not None else self._turn_index
        # Single resolved path so a test monkeypatching just one of
        # session_store.DB_PATH / user_store.DB_PATH can't silently split the
        # writes — both calls below land on the same target.
        db_path = session_store.DB_PATH
        try:
            intent = await classify_turn_intent(user_text)
            content_id = get_active_content_id(self._session_id)
            topic_card = (
                raw_store.get_topic_card(content_id, db_path=raw_store.DB_PATH)
                if content_id
                else {}
            )
            topic_prompt_label = (
                raw_store.get_topic_card_generator_version(
                    content_id, db_path=raw_store.DB_PATH
                )
                if content_id and topic_card
                else None
            )
            profile_card = get_profile_card(db_path=db_path)
            policy = select_response_policy(
                intent,
                topic_card=topic_card,
                profile_card=profile_card,
                topic_content_id=content_id,
            )
            policy_message_obj = compose_policy_injection(policy)
            policy_message = policy_message_obj["content"]
            chat_ctx.add_message(role="system", content=policy_message)
            append_policy_log(
                self._session_id,
                turn_index=effective_turn,
                intent=intent,
                opening_angle=policy.opening_angle,
                hook_anchor=policy.hook_anchor or None,
                next_move_type=policy.next_move_type,
                topic_content_id=content_id,
                topic_prompt_label=topic_prompt_label,
                profile_attr_count=len(profile_card),
                db_path=db_path,
            )
            # Mirror policy selection into Langfuse turn metadata AND the
            # composed directive into the per-turn trace's chat-array input
            # (so operators see the exact shaping the LLM received).
            tracing.buffer_policy(
                intent=intent,
                opening_angle=policy.opening_angle,
                hook_anchor=policy.hook_anchor or None,
                next_move_type=policy.next_move_type,
                content_id=content_id,
                composed_message=policy_message,
            )
        except Exception:
            logger.warning(
                "inject_response_policy_for_turn failed for session %s turn %d",
                self._session_id,
                effective_turn,
                exc_info=True,
            )

    async def inject_lens_for_turn(
        self,
        chat_ctx: ChatContext,
        user_text: str,
        *,
        turn_index: int | None = None,
    ) -> None:
        """Pick lens, inject system message, log activation.

        Shared by both turn-entry paths since LiveKit doesn't unify them:
          - voice (STT): on_user_turn_completed → this method
          - text (chat box): _safe_text_input_cb → this method

        Fail-soft: a memory bug must never break the conversation.

        Turn counter management: when called via `inject_*_for_turn`
        directly (legacy / test path), the method advances
        `self._turn_index` itself in `finally`. When the caller supplies
        an explicit `turn_index`, the caller owns the counter and we
        skip the bump — required so lens+policy paired with
        `asyncio.gather` write the SAME turn_index. Callers should
        bump `_turn_index` themselves after gathering.
        """
        if self._session_id is None:
            return  # safety — should never happen post-construction
        caller_owns_counter = turn_index is not None
        effective_turn = turn_index if turn_index is not None else self._turn_index
        try:
            from .tools._common import get_active_content_id

            result = inject_per_turn(
                chat_ctx,
                user_text=user_text,
                session_id=self._session_id,
                turn_index=effective_turn,
                topic=self._current_topic,
                content_id=get_active_content_id(self._session_id),
            )
            # Mirror lens metadata + composed message into Langfuse tracing.
            # Buffered now, attached to the assistant turn when it emits.
            tracing.buffer_lens(
                lens_name=result.lens_name,
                chosen_by=result.chosen_by,
                facts_count=result.facts_count,
                composed_message=result.composed_message,
            )
            # Mirror Topic Card + Profile Card injection state. `inject_per_turn`
            # already loaded both cards; re-using its result avoids a second
            # round-trip to raw_store / session_store. The composed messages
            # are passed through so the per-turn trace's `input` chat array
            # shows the literal text the LLM saw.
            tracing.buffer_topic_card(
                content_id=result.topic_content_id,
                attrs_count=result.topic_attrs_count,
                composed_message=result.topic_card_message,
            )
            tracing.buffer_profile_card(
                attrs_count=result.profile_attrs_count,
                source=result.profile_source,
                composed_message=result.profile_card_message,
            )
        except Exception:
            logger.warning(
                "inject_per_turn failed for session %s turn %d",
                self._session_id,
                effective_turn,
                exc_info=True,
            )
        finally:
            if not caller_owns_counter:
                self._turn_index += 1

    @override
    async def on_user_turn_completed(
        self,
        turn_ctx: ChatContext,
        new_message,  # livekit ChatMessage
    ) -> None:
        """Voice (STT) entry point: inject lens-aware context before the LLM responds.

        First: if user_text is a /help trigger, emit the pre-rendered help
        message via TTS and skip the LLM for this turn entirely.
        Otherwise: delegate to inject_lens_for_turn.
        """
        if self._session_id is None:
            return  # safety — should never happen post-construction
        user_text = getattr(new_message, "text_content", "") or ""

        # /help bypass — pre-rendered, no LLM call.
        # Must `raise StopResponse()` to actually skip the LLM; just returning
        # from this hook lets the framework continue and generate a response.
        if await _try_help_bypass(self.session, user_text, source="voice"):
            self._turn_index += 1  # keep counter monotonic across all turn types
            raise StopResponse()

        # Stop bypass — control event halted deterministically before the LLM.
        # Same StopResponse pattern as /help.
        if await _try_stop_bypass(self.session, user_text, source="voice"):
            self._turn_index += 1
            raise StopResponse()

        # Pre-allocate the upcoming turn's Langfuse trace_id BEFORE the
        # inject methods fire any per-turn sub-agent calls. LiveKit's
        # `conversation_item_added` event for the user message arrives
        # AFTER this hook returns (framework commits the message
        # internally during generate_reply), so without this call the
        # intent_classifier observation would attribute to the previous
        # turn's trace_id. See `tracing.begin_user_turn` for the
        # event-ordering rationale.
        tracing.begin_user_turn()

        # Snapshot turn_index so lens + policy write the SAME value to
        # their respective logs (load-bearing for the Roadmap 5 dual-log
        # join). Gather concurrently — neither mutates shared state
        # incompatibly (each appends one system message; ordering between
        # the two appends is semantically irrelevant), and the classifier
        # latency overlaps with the lens path's tracing IO.
        current_turn = self._turn_index
        await asyncio.gather(
            self.inject_lens_for_turn(turn_ctx, user_text, turn_index=current_turn),
            self.inject_response_policy_for_turn(
                turn_ctx, user_text, turn_index=current_turn
            ),
        )
        self._turn_index += 1

    @override
    async def tts_node(
        self, text: AsyncIterable[str], model_settings: ModelSettings
    ) -> AsyncIterable[AudioFrame]:
        """Normalise text before synthesis to fix common TTS mispronunciations."""

        async def _normalised() -> AsyncIterable[str]:
            async for chunk in text:
                yield normalize_for_speech(chunk)

        return Agent.default.tts_node(self, _normalised(), model_settings)


# Suppress noisy "no request_id provided for TTS" warning from livekit.agents.
# Kokoro TTS (via OpenAI-compatible API) doesn't set request_id, triggering this.
class _SuppressTTSRequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return "no request_id provided for TTS" not in record.getMessage()


# Prewarm VAD once at process startup so the first session has no load lag.
# MultilingualModel CANNOT be prewarmed — its __init__ calls
# get_job_context().inference_executor (turn_detector/base.py:211), which only
# resolves inside an entrypoint. The Dockerfile pre-downloads the HF files so
# inline construction in session() is cheap.
# Gmail auth is validated here (interactive=False → missing/expired token raises
# RuntimeError instead of opening a browser), so the worker fails fast before
# any session if creds are gone.
def prewarm(proc: JobProcess):
    logging.getLogger("livekit.agents").addFilter(_SuppressTTSRequestIdFilter())
    proc.userdata["vad"] = silero.VAD.load()
    tracing.init()
    get_gmail_service(interactive=False)


def _schedule_regen_if_stale(db_path: Path | None = None) -> None:
    """Fire Profile Card regen if facts have changed since the last regen.

    The frontend container has no LLM stack, so the data-layer regen hook
    in `user_store.add_fact` silently no-ops on UI writes. The agent
    (which DOES have the LLM stack) picks up the slack at session start:
    cheap staleness check, fire-and-forget schedule if stale.
    """
    if not user_store.is_profile_stale(db_path=db_path or user_store.DB_PATH):
        return
    from knowledge import profile_processor

    profile_processor.schedule_regeneration(db_path)


server = AgentServer(
    setup_fnc=prewarm,
    job_memory_warn_mb=1500,  # default 500; baseline ~1 GB with VAD + STT + TTS
    job_memory_limit_mb=2500,  # hard kill if leak; Docker mem_limit=3g is the last resort
    # Cap idle workers. livekit defaults to one per vCPU (8 on Hetzner
    # 16gb). Each worker re-imports langchain post-fork (~250 MB × N).
    # Scale past 2: drop langchain for openai.AsyncOpenAI (see PR #295).
    num_idle_processes=2,
)  # type: ignore[call-arg]


@server.rtc_session(agent_name="newsletter")
async def session(ctx: JobContext):
    # Use room name as session_id so the frontend can restore transcripts by room.
    session_id = ctx.room.name or ctx.job.metadata or str(uuid.uuid4())

    # If this session already exists (agent rejoining after user refresh),
    # skip creating a duplicate — just continue appending turns.
    existing_turns = session_store.get_session_turns(session_id)
    is_rejoin = len(existing_turns) > 0

    # Tag OTel spans with session_id so Langfuse groups traces by session.
    # On rejoin, continue turn numbering from where the previous connection left off.
    tracing.set_session_id(session_id, initial_turn_count=len(existing_turns))

    # Pick up any facts written from a no-LLM caller (frontend container).
    # Fire-and-forget; the regen completes in 5–30s while session start
    # continues. First turn may inject a stale Profile Card; subsequent
    # turns pick up the fresh one.
    _schedule_regen_if_stale()

    if not is_rejoin:
        session_store.create_session(
            session_id,
            prompt_n_docstrings_hash=_PROMPT_HASH,
            model_config_hash=_PRIMARY_MODEL_LABEL,
            main_agent_prompt_label=_MAIN_AGENT_PROMPT_LABEL,
        )

    # Build chat context and load prior turns BEFORE creating the agent,
    # so the LLM sees full conversation history from the start.
    # Qwen via Ollama drops mid-conversation system messages; inject as user instead.
    _primary = model_config.get("primary", {})
    _is_ollama_qwen = (
        _primary.get("provider") == "ollama"
        and "qwen" in _primary.get("model", "").lower()
    )
    chat_ctx = build_chat_context(system_as_user=_is_ollama_qwen)
    if is_rejoin:
        for turn in existing_turns:
            if turn.role in ("user", "assistant"):
                chat_ctx.add_message(role=turn.role, content=turn.content)
        logger.info(
            "Rejoin session %s with %d prior turns", session_id, len(existing_turns)
        )

    llm = build_agent_llm()

    @llm.on("llm_availability_changed")
    def _on_llm_availability(event):
        logger.warning(
            "LLM availability changed: %s -> %s",
            event.llm,
            "available" if event.available else "unavailable",
        )

    # Semantic EOU detector — without it, VAD acoustic silence (~0.55s) alone
    # fires per-turn callbacks mid-utterance, fragmenting one user thought into
    # 6+ micro-turns. Constructed inline (not prewarmed) because __init__
    # requires a JobContext (turn_detector/base.py:211). Matches the canonical
    # livekit/agents basic_agent.py pattern. Cheap because the Dockerfile
    # pre-downloads the HF files. Hold the ref so the per-session language
    # logger below can call supports_language() on the same instance.
    turn_detector = MultilingualModel()

    agent_session: AgentSession = AgentSession(
        stt=groq.STT(model="whisper-large-v3-turbo"),
        llm=llm,
        tts=build_agent_tts(),
        vad=ctx.proc.userdata["vad"],  # type: ignore[attr-defined]
        turn_detection=turn_detector,
        # 4.0s ceiling for the EOU wait; covers the dominant 2-3s mid-sentence
        # pause cluster in production speech (default 3.0s was at the edge).
        max_endpointing_delay=4.0,
    )

    # Log the first transcript's language per session and warn if the turn
    # detector won't support it — when supports_language() returns False, the
    # detector is silently skipped (audio_recognition.py:543-544) and pure-VAD
    # endpointing takes over, reintroducing the fragmentation bug invisibly.
    # Groq STT defaults to language="en" so this should always log "en" in
    # the current config; surfaces drift if STT config changes.
    _language_logged = False

    @agent_session.on("user_input_transcribed")
    def on_user_input_transcribed(event) -> None:  # type: ignore[no-untyped-def]
        nonlocal _language_logged
        if _language_logged or not getattr(event, "is_final", False):
            return
        _language_logged = True
        lang = getattr(event, "language", None)

        async def _check_and_log() -> None:
            try:
                supported = await turn_detector.supports_language(lang)
            except (
                Exception
            ):  # noqa: BLE001 — observability path, must not break the session
                logger.exception("supports_language check failed for lang=%r", lang)
                return
            logger.info(
                "STT language=%r turn_detector_supports=%s (session=%s)",
                lang,
                supported,
                session_id,
            )
            if not supported:
                logger.warning(
                    "Turn detector does not support language %r — falling back to "
                    "pure-VAD endpointing. Voice fragmentation bug may reappear "
                    "invisibly. Check STT config (Groq STT defaults to 'en').",
                    lang,
                )

        asyncio.create_task(_check_and_log())

    # Capture transcript turns from the agent session
    @agent_session.on("conversation_item_added")
    def on_conversation_item(event) -> None:  # type: ignore[no-untyped-def]
        item = event.item
        if not hasattr(item, "role") or not hasattr(item, "text_content"):
            return
        role = item.role if isinstance(item.role, str) else str(item.role)
        text = item.text_content
        if role in ("assistant", "user") and text:
            logger.debug("Captured turn: %s: %s", role, text[:80])
            session_store.append_turn(session_id, role, text)
            # Pass LiveKit per-turn data from ChatMessage
            turn_metrics = dict(item.metrics) if hasattr(item, "metrics") else None
            tracing.emit_turn_trace(
                role=role,
                content=text,
                metrics=turn_metrics,
                interrupted=getattr(item, "interrupted", False),
                transcript_confidence=getattr(item, "transcript_confidence", None),
            )

    # --- Capture tool calls ---
    @agent_session.on("function_tools_executed")
    def on_tools_executed(event) -> None:  # type: ignore[no-untyped-def]
        for call, output in event.zipped():
            result_text = output.output if output else None
            is_error = output.is_error if output else False
            call_id = getattr(call, "call_id", None)
            session_store.append_tool_call(
                session_id=session_id,
                tool_name=call.name,
                arguments=call.arguments,
                result=result_text,
                is_error=is_error,
            )
            session_store.append_turn(
                session_id,
                "tool_call",
                f"{call.name}({call.arguments[:200] if call.arguments else ''})",
                tool_call_id=call_id,
            )
            if result_text is not None:
                tool_row_content = (
                    f"[TOOL ERROR]\n{result_text}" if is_error else result_text
                )
                session_store.append_turn(
                    session_id,
                    "tool",
                    tool_row_content,
                    tool_call_id=call_id,
                )
            tracing.emit_turn_trace(
                role="tool_call",
                content="",
                tool_name=call.name,
                tool_args=call.arguments,
                tool_result=result_text,
            )

    # --- Capture LLM metrics ---
    @agent_session.on("metrics_collected")
    def on_metrics(event) -> None:  # type: ignore[no-untyped-def]
        from livekit.agents.metrics.base import LLMMetrics

        metrics = event.metrics
        if not isinstance(metrics, LLMMetrics):
            return
        is_fallback = metrics.label != _PRIMARY_MODEL_LABEL
        session_store.append_llm_event(
            session_id=session_id,
            model_label=metrics.label,
            is_fallback=is_fallback,
            ttft_ms=metrics.ttft * 1000,
            total_ms=metrics.duration * 1000,
            input_tokens=metrics.prompt_tokens,
            output_tokens=metrics.completion_tokens,
            prompt_label=_MAIN_AGENT_PROMPT_LABEL,
        )
        tracing.buffer_llm_metrics(
            model=metrics.label,
            input_tokens=metrics.prompt_tokens,
            output_tokens=metrics.completion_tokens,
            ttft_ms=metrics.ttft * 1000,
            is_fallback=is_fallback,
        )

    # --- Idle timeout: shut down agent if user doesn't rejoin within N seconds ---
    _IDLE_TIMEOUT_SECONDS = 5 * 60  # 5 minutes
    _idle_task: asyncio.Task | None = None

    @ctx.room.on("participant_disconnected")
    def _on_user_left(participant):
        nonlocal _idle_task
        # Only start idle timer for user participants, not other agents.
        if not participant.identity.startswith("user"):
            return
        logger.info(
            "User disconnected: identity=%s — starting %ds idle timer",
            participant.identity,
            _IDLE_TIMEOUT_SECONDS,
        )

        async def _shutdown_after_idle():
            await asyncio.sleep(_IDLE_TIMEOUT_SECONDS)
            logger.info(
                "Idle timeout reached — shutting down agent session %s", session_id
            )
            end_session_and_summarize(session_id)
            ctx.shutdown(reason="idle timeout")

        _idle_task = asyncio.create_task(_shutdown_after_idle())

    @ctx.room.on("participant_connected")
    def _on_user_joined(participant):
        nonlocal _idle_task
        if not participant.identity.startswith("user"):
            return
        if _idle_task and not _idle_task.done():
            _idle_task.cancel()
            logger.info(
                "User reconnected: identity=%s — cancelled idle timer",
                participant.identity,
            )
            _idle_task = None

    async def _safe_text_input_cb(
        sess: AgentSession, ev: room_io.TextInputEvent
    ) -> None:
        """Like the default callback, but tolerate non-interruptible speech.

        Text input goes straight to generate_reply, bypassing
        on_user_turn_completed. So the /help bypass and lens injection must
        also be invoked here — otherwise typed "/help" reaches the LLM and
        typed turns get an un-personalised response.
        """
        try:
            await sess.interrupt()
        except RuntimeError:
            pass

        if await _try_help_bypass(sess, ev.text, source="text"):
            return

        if await _try_stop_bypass(sess, ev.text, source="text"):
            return

        # Same pre-allocation reason as on_user_turn_completed: the user
        # message gets committed to history by sess.generate_reply()
        # below, AFTER inject_response_policy_for_turn has already
        # fired its intent_classifier sub-agent call.
        tracing.begin_user_turn()

        # Voice path mutates the writable turn_ctx given by LiveKit; for the
        # text path we copy the read-only Agent.chat_ctx, mutate the copy,
        # then commit via update_chat_ctx so the lens system message is
        # included in the LLM call generate_reply triggers below.
        agent = sess.current_agent
        if isinstance(agent, NewsletterAssistant):
            new_ctx = agent.chat_ctx.copy()
            # Same gather + shared turn_index pattern as the voice path
            # (see on_user_turn_completed for rationale).
            current_turn = agent._turn_index
            await asyncio.gather(
                agent.inject_lens_for_turn(new_ctx, ev.text, turn_index=current_turn),
                agent.inject_response_policy_for_turn(
                    new_ctx, ev.text, turn_index=current_turn
                ),
            )
            agent._turn_index += 1
            await agent.update_chat_ctx(new_ctx)

        sess.generate_reply(user_input=ev.text)

    await agent_session.start(
        room=ctx.room,
        agent=NewsletterAssistant(chat_ctx=chat_ctx, session_id=session_id),
        room_options=room_io.RoomOptions(
            audio_input=room_io.AudioInputOptions(),
            text_input=room_io.TextInputOptions(
                text_input_cb=_safe_text_input_cb,
            ),
            # Keep agent alive during brief disconnects (e.g. page refresh)
            # so the same session persists without spinning up a new agent.
            close_on_disconnect=False,
        ),
    )

    if is_rejoin:
        await agent_session.generate_reply(
            instructions=dedent(
                """\
                The user has reconnected after a page refresh.
                Briefly acknowledge you're still here and ready to continue.
            """
            )
        )
    else:
        has_history = session_store.get_last_session_summary() is not None
        if has_history:
            await agent_session.generate_reply(
                instructions=dedent(
                    """\
                    One short line only. Greet the user for the time of day
                    and ask what they'd like to look at. No memory-recap, no
                    multi-clause sentence — keep it to under ten words.
                """
                )
            )
        else:
            await agent_session.generate_reply(
                instructions=dedent(
                    """\
                    One short line only. Greet the user for the time of day
                    and ask which newsletter they'd like to start with. Keep
                    it to under fifteen words.
                """
                )
            )

    # Fallback: if shutdown happens without idle timeout (e.g. room close),
    # still end the session and spawn summary generation.
    async def on_shutdown() -> None:
        tracing.flush_pending()
        end_session_and_summarize(session_id)

    ctx.add_shutdown_callback(on_shutdown)


if __name__ == "__main__":
    agents.cli.run_app(server)
