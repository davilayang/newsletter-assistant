# src/agent/agent.py
# LiveKit voice agent — agent definition and session wiring.

import asyncio
import hashlib
import logging
import sqlite3
import uuid

from datetime import UTC, datetime
from pathlib import Path
from textwrap import dedent
from typing import AsyncIterable, override

from ._import_guard import preimport_langchain_without_transformers

# Must run before the first import below that reaches langchain — see the
# function's docstring for what it saves and why it is safe.
preimport_langchain_without_transformers()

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
    inference,
    room_io,
)
from livekit.agents.metrics import LLMMetrics
from livekit.agents.voice.turn import TurnHandlingOptions
from livekit.plugins.turn_detector.multilingual import MultilingualModel
from livekit.rtc import AudioFrame

from . import tracing
from .help import is_help_request, load_help
from .input import normalize_stt_input
from .memory import build_chat_context, end_session_and_summarize, inject_per_turn
from .model_factory import (
    build_agent_llm,
    build_agent_stt,
    build_agent_tts,
    model_config,
)
from .speech import buffered_normalize_stream

logger = logging.getLogger(__name__)


from .articulation import resolve_event_agent
from .tools import (
    ask_about_content,
    fetch_subscription,
    fetch_subscription_item,
    fetch_user_content,
    list_subscription_sources,
    recall,
    resume_last_piece,
    save_brief,
    save_note,
    start_apply_coaching,
)
from .tools._common import pin_resume_target
from .tools.user_context import get_user_context, start_user_context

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
    save_brief,
    recall,
    resume_last_piece,
    get_user_context,
    # TODO: Unregistered for now, added when main prompt enables it
    # update_profile,
    start_apply_coaching,
]


def _session_tools(user_context_tool) -> list:
    """Production tools with this session's get_user_context swapped in, or left
    out when there is none (Notion context not configured)."""
    return [
        user_context_tool if t is get_user_context else t
        for t in _ALL_TOOLS
        if t is not get_user_context or user_context_tool is not None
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
    2. **Per-turn context injection.** Each user turn (voice or text) goes
       through ``inject_context_for_turn`` which appends the Topic Card +
       Profile Card system messages to the chat context and mirrors the
       activation into Langfuse. Fail-soft — a memory bug must never break
       the conversation.

    LiveKit pipeline hooks overridden here:
      - ``on_user_turn_completed``: voice (STT) entry point. Catches /help
        triggers before the LLM, then delegates to context injection.
      - ``tts_node``: pre-TTS text normalisation (decimal numbers, common
        mispronunciations) via ``normalize_for_speech``.

    The text-input path (chat box) wires up separately in ``entrypoint``
    via ``room.register_text_stream_handler``; both paths share
    ``inject_context_for_turn``.

    See: https://docs.livekit.io/agents/logic/nodes/
    """

    def __init__(
        self,
        chat_ctx: ChatContext | None = None,
        *,
        session_id: str | None = None,
        tools: list | None = None,
    ) -> None:
        instructions = _MAIN_AGENT_PROMPT_SOURCE
        logger.debug(instructions)

        super().__init__(
            instructions=instructions,
            chat_ctx=chat_ctx,
            tools=tools if tools is not None else _ALL_TOOLS,  # type: ignore[arg-type]
            allow_interruptions=True,
        )
        self._session_id = session_id
        self._turn_index = 0

    async def inject_context_for_turn(
        self,
        chat_ctx: ChatContext,
        user_text: str,
        *,
        turn_index: int | None = None,
    ) -> None:
        """Inject Topic Card + Profile Card system messages for this turn.

        Shared by both turn-entry paths since LiveKit doesn't unify them:
          - voice (STT): on_user_turn_completed → this method
          - text (chat box): _safe_text_input_cb → this method

        Fail-soft: a memory bug must never break the conversation.

        Turn counter management: when the caller supplies an explicit
        `turn_index`, the caller owns the counter and we skip the bump.
        Otherwise the method advances `self._turn_index` itself in `finally`.
        The turn-entry paths in `on_user_turn_completed` and
        `_safe_text_input_cb` use this so they can pre-allocate the
        Langfuse trace_id against the same turn_index.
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
                content_id=get_active_content_id(self._session_id),
            )
            # Mirror Topic Card + Profile Card injection state. `inject_per_turn`
            # already loaded both cards; re-using its result avoids a second
            # round-trip to corpus / session_store. The composed messages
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
        """Voice (STT) entry point: inject Topic/Profile context before the LLM responds.

        First: if user_text is a /help trigger, emit the pre-rendered help
        message via TTS and skip the LLM for this turn entirely.
        Otherwise: delegate to inject_context_for_turn.
        """
        if self._session_id is None:
            return  # safety — should never happen post-construction
        raw_text = getattr(new_message, "text_content", "") or ""

        # Rewrite STT garbles (e.g. "knowledge QE" → "knowledge queue") BEFORE
        # the help/stop matchers and the LLM see the text. `text_content` is a
        # read-only property in livekit-agents; mutating `content` is what
        # persists to the ChatContext + transcript. Mutate only when the
        # rewrite actually changes something to avoid invalidating LiveKit's
        # speculative response on every turn.
        user_text = normalize_stt_input(raw_text)
        if user_text != raw_text:
            new_message.content = [user_text]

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
        # inject method fires any per-turn sub-agent calls. LiveKit's
        # `conversation_item_added` event arrives AFTER this hook returns.
        tracing.begin_user_turn()

        current_turn = self._turn_index
        await self.inject_context_for_turn(turn_ctx, user_text, turn_index=current_turn)
        self._turn_index += 1

    @override
    async def tts_node(
        self, text: AsyncIterable[str], model_settings: ModelSettings
    ) -> AsyncIterable[AudioFrame]:
        """Normalise text before synthesis to fix common TTS mispronunciations.

        Uses a sentence-boundary buffer so regex rules survive LLM stream chunks
        that split tokens like ``OpenAI`` or ``98.3%`` mid-pattern.
        """
        return Agent.default.tts_node(
            self, buffered_normalize_stream(text), model_settings
        )


# Suppress noisy "no request_id provided for TTS" warning from livekit.agents.
# Kokoro TTS (via OpenAI-compatible API) doesn't set request_id, triggering this.
class _SuppressTTSRequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return "no request_id provided for TTS" not in record.getMessage()


def build_turn_handling(turn_detector: object) -> TurnHandlingOptions:
    """Turn-handling knobs, in one place so tests can assert them.

    Replaces the deprecated `turn_detection=` / `max_endpointing_delay=`
    kwargs. Every value is pinned because LiveKit infers unset ones from
    things invisible here — `interruption.mode` in particular comes from
    process launch mode, so leaving it unset makes dev and prod disagree.

    `max_delay` (wait while the detector says unfinished) 4.0s covers this
    user's 2-3s mid-sentence pauses. `min_delay` (wait once it says finished)
    1.2s: the 0.5s default split one thought into several turns (#584). The
    detector is required: VAD silence alone fragments turns.
    """
    return TurnHandlingOptions(
        turn_detection=turn_detector,  # type: ignore[typeddict-item]
        endpointing={"min_delay": 1.2, "max_delay": 4.0},
        interruption={"mode": "vad"},
    )


# VAD is prewarmed so the first session pays no load lag. MultilingualModel
# CANNOT be — its __init__ needs a JobContext (turn_detector/base.py:211); the
# Dockerfile pre-downloads its HF files so inline construction is cheap.
# Gmail auth is NOT validated here — a dead token must not kill the worker for
# non-Gmail sources; it fails soft at call time instead (from_email.py).
def prewarm(proc: JobProcess):
    logging.getLogger("livekit.agents").addFilter(_SuppressTTSRequestIdFilter())
    # 0.55 is the old livekit-plugins-silero default; the bundled VAD defaults
    # to 0.25, which would cut speech-end 300ms early and refragment turns.
    proc.userdata["vad"] = inference.VAD(model="silero", min_silence_duration=0.55)
    tracing.init()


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
    # default 10.0s; prod init measured 9.7s and the pool respawn-looped once
    # it crossed. Measured in the prod container, the guard above halves the
    # import behind that init (13.5s -> 6.8s cold), so ~5s is the expectation
    # and 30s is ~6x it. No higher: ProcPool.start() blocks worker
    # registration for this + 2s, so it is also how long a genuinely failing
    # boot looks hung.
    initialize_process_timeout=30.0,
    job_memory_warn_mb=1500,  # default 500; baseline ~1 GB with VAD + STT + TTS
    job_memory_limit_mb=2500,  # hard kill if leak; Docker mem_limit=3g is the last resort
    # Cap idle workers. livekit defaults to one per vCPU (8 on Hetzner
    # 16gb). Each worker re-imports langchain post-fork (~250 MB × N).
    # Scale past 2: drop langchain for openai.AsyncOpenAI (see PR #295).
    num_idle_processes=2,
)  # type: ignore[call-arg]


async def _greet(
    agent_session: AgentSession, session_id: str, *, is_rejoin: bool
) -> None:
    # Pin on rejoin too: the pin lives in process memory, lost on agent restart.
    resume_row = pin_resume_target(session_id)
    if is_rejoin:
        await agent_session.generate_reply(
            instructions=dedent(
                """\
                The user has reconnected after a page refresh.
                Briefly acknowledge you're still here and ready to continue.
            """
            )
        )
    elif resume_row is not None:
        byline = f" by {resume_row.author}" if resume_row.author else ""
        await agent_session.generate_reply(
            instructions=dedent(
                f"""\
                One short line only. Greet the user for the time of day and
                offer to pick up the piece from last time: "{resume_row.title}"{byline}.
                Name it briefly and end on one yes-or-no question about picking
                it back up. Mention nothing else. Speak English: if the title
                is in another language, name it by its English meaning.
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
    # Sync the user's Notion context pages in the background; the tool waits briefly for it.
    user_context_tool = start_user_context()

    if not is_rejoin:
        session_store.create_session(
            session_id,
            prompt_n_docstrings_hash=_PROMPT_HASH,
            model_config_hash=_PRIMARY_MODEL_LABEL,
            main_agent_prompt_label=_MAIN_AGENT_PROMPT_LABEL,
        )

    # Registered before start() so a room deleted during startup still ends
    # and summarises the session.
    async def on_shutdown() -> None:
        tracing.flush_pending()
        end_session_and_summarize(session_id)

    ctx.add_shutdown_callback(on_shutdown)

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
        stt=build_agent_stt(),
        llm=llm,
        tts=build_agent_tts(),
        vad=ctx.proc.userdata["vad"],  # type: ignore[attr-defined]
        turn_handling=build_turn_handling(turn_detector),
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
            turn_agent = resolve_event_agent(
                session_id,
                current_agent_is_main=isinstance(
                    agent_session.current_agent, NewsletterAssistant
                ),
            )
            try:
                session_store.record_message(session_id, role, text, agent=turn_agent)
            except sqlite3.IntegrityError:
                # Frontend can delete a session via the UI trash button after
                # the user disconnects but before LiveKit drains its event
                # queue — a late `conversation_item_added` then tries to
                # append against a sessions row that no longer exists. Race
                # is benign (the session is gone on purpose); log and drop.
                logger.warning(
                    "record_message: dropping late %s turn for session %s "
                    "(sessions row gone — frontend likely deleted it)",
                    role,
                    session_id,
                )
                return
            # Pass LiveKit per-turn data from ChatMessage
            turn_metrics = dict(item.metrics) if hasattr(item, "metrics") else None
            tracing.emit_turn_trace(
                role=role,
                content=text,
                metrics=turn_metrics,
                interrupted=getattr(item, "interrupted", False),
                transcript_confidence=getattr(item, "transcript_confidence", None),
                agent=turn_agent,
            )

    # --- Capture tool calls ---
    @agent_session.on("function_tools_executed")
    def on_tools_executed(event) -> None:  # type: ignore[no-untyped-def]
        calls = list(event.zipped())
        # A function_tools_executed event carrying >1 call IS one parallel-tool
        # batch (the LLM saw them as a single assistant message). Tag its events
        # with a shared group_id so replay can collapse them back; a lone call
        # needs no grouping. Prefer the provider's own group_id when present.
        batch_id = uuid.uuid4().hex if len(calls) > 1 else None
        for call, output in calls:
            result_text = output.output if output else None
            is_error = output.is_error if output else False
            call_id = getattr(call, "call_id", None)
            group_id = getattr(call, "group_id", None) or batch_id
            call_agent = resolve_event_agent(
                session_id,
                current_agent_is_main=isinstance(
                    agent_session.current_agent, NewsletterAssistant
                ),
                tool_name=call.name,
            )
            # One atomic write: enriched tool_calls row + ordered tool_call/
            # tool_result events.
            try:
                session_store.record_tool_call(
                    session_id,
                    tool_name=call.name,
                    arguments=call.arguments,
                    result=result_text,
                    is_error=is_error,
                    provider_call_id=call_id,
                    group_id=group_id,
                    agent=call_agent,
                )
            except sqlite3.IntegrityError:
                # Same late-delete race the transcript path guards: the
                # frontend can delete the session before LiveKit drains a
                # trailing function_tools_executed. The sessions row is gone
                # on purpose — log and drop this call.
                logger.warning(
                    "record_tool_call: dropping late tool exec for session %s "
                    "(sessions row gone — frontend likely deleted it)",
                    session_id,
                )
                continue
            tracing.emit_turn_trace(
                role="tool_call",
                content="",
                tool_name=call.name,
                tool_args=call.arguments,
                tool_result=result_text,
            )

    # --- Capture LLM metrics ---
    # On the LLM, not the session: session-level metrics_collected is deprecated.
    @llm.on("metrics_collected")
    def on_metrics(metrics: LLMMetrics) -> None:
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
    _left_write: asyncio.Task | None = None

    def _set_left(left_at: str, left_identity: str) -> None:
        """Publish who left and when on the agent's participant, so another tab can
        find and rejoin this session ("" clears). Not room metadata: LiveKit shows
        that ~4.3s late, long enough for a refreshed page to see no session.

        Writes are chained so a rejoin's clear never lands before the leave it follows.
        """
        nonlocal _left_write
        previous = _left_write

        async def _write() -> None:
            if previous:
                await previous
            try:
                await ctx.room.local_participant.set_attributes(
                    {"left_at": left_at, "left_identity": left_identity}
                )
            except Exception:
                logger.warning("Agent left-mark update failed", exc_info=True)

        _left_write = asyncio.create_task(_write())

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
        _set_left(datetime.now(UTC).isoformat(), participant.identity)

    @ctx.room.on("participant_connected")
    def _on_user_joined(participant):
        nonlocal _idle_task
        if not participant.identity.startswith("user"):
            return
        _set_left("", "")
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
        on_user_turn_completed. So the /help bypass and context injection
        must also be invoked here — otherwise typed "/help" reaches the LLM
        and typed turns get an un-personalised response.
        """
        try:
            await sess.interrupt()
        except RuntimeError:
            pass

        # Typed input is canonical by definition — no STT garbles to rewrite.
        # Skipping avoids surprising the typist if a rule false-matches.
        text = ev.text

        if await _try_help_bypass(sess, text, source="text"):
            return

        if await _try_stop_bypass(sess, text, source="text"):
            return

        # Pre-allocate trace_id BEFORE sub-agent calls fire (same reason
        # as on_user_turn_completed — message commit happens later).
        tracing.begin_user_turn()

        # Voice path mutates the writable turn_ctx given by LiveKit; for the
        # text path we copy the read-only Agent.chat_ctx, mutate the copy,
        # then commit via update_chat_ctx so the injected Topic/Profile
        # system messages are included in the LLM call generate_reply triggers below.
        agent = sess.current_agent
        if isinstance(agent, NewsletterAssistant):
            new_ctx = agent.chat_ctx.copy()
            current_turn = agent._turn_index
            await agent.inject_context_for_turn(new_ctx, text, turn_index=current_turn)
            agent._turn_index += 1
            await agent.update_chat_ctx(new_ctx)

        sess.generate_reply(user_input=text)

    await agent_session.start(
        room=ctx.room,
        agent=NewsletterAssistant(
            chat_ctx=chat_ctx,
            session_id=session_id,
            tools=_session_tools(user_context_tool),
        ),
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

    await _greet(agent_session, session_id, is_rejoin=is_rejoin)


if __name__ == "__main__":
    agents.cli.run_app(server)
