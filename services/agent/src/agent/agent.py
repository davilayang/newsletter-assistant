# src/agent/agent.py
# LiveKit voice agent — agent definition and session wiring.

import asyncio
import hashlib
import logging
import uuid

from pathlib import Path
from textwrap import dedent
from typing import AsyncIterable

from knowledge import session_store
from livekit import agents
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    ChatContext,
    JobContext,
    JobProcess,
    ModelSettings,
    room_io,
)
from livekit.plugins import groq, silero
from livekit.rtc import AudioFrame

from . import tracing
from .memory import build_chat_context, end_session_and_summarize
from .model_factory import build_agent_llm, build_agent_tts, model_config
from .speech import normalize_for_speech
from .sub_agent import sub_agent_call

logger = logging.getLogger(__name__)

# Context compression thresholds (A3)
COMPRESSION_THRESHOLD_CHARS = 16_000  # ~4000 tokens at len/4 heuristic
KEEP_RECENT_MESSAGES = 8  # keep last N messages verbatim during compression

_COMPRESSION_PROMPT = """\
Compress the following conversation transcript into a concise summary.

Rules:
- Preserve all [content_id: ...] references exactly as they appear.
- Preserve key facts, user decisions, article titles, and topics discussed.
- Preserve any user requests or follow-up intentions.
- Use plain text, no markdown formatting.
- Be concise but do not lose important information."""


def _context_chars(items: list) -> int:  # type: ignore[type-arg]
    """Sum character length of text content in ChatContext items."""
    total = 0
    for item in items:
        if hasattr(item, "text_content"):
            total += len(item.text_content or "")
    return total


from core.gmail.client import get_gmail_service

from .newsletters import NEWSLETTER_NAMES
from .tools import (
    fetch_listing_article,
    fetch_newsletter,
    fetch_user_content,
    index_content,
    list_newsletters,
    recall,
    save_note,
)

# Validate Gmail auth at import time so the agent fails fast before any session starts.
# Pass interactive=False so a missing/expired token raises RuntimeError instead of
# blocking the process trying to open a browser.
get_gmail_service(interactive=False)


import jinja2

_MAIN_AGENT_PROMPT_PATH = Path(__file__).parent / "prompts" / "main_agent.j2"
_MAIN_AGENT_PROMPT_SOURCE = _MAIN_AGENT_PROMPT_PATH.read_text()
_MAIN_AGENT_PROMPT_TEMPLATE = jinja2.Template(_MAIN_AGENT_PROMPT_SOURCE)

# Tools list for hash computation and agent init
_ALL_TOOLS = [
    list_newsletters,
    fetch_newsletter,
    fetch_listing_article,
    fetch_user_content,
    save_note,
    index_content,
    recall,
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
    "Agent config — prompt_n_docstrings_hash=%s, primary_model=%s",
    _PROMPT_HASH,
    _PRIMARY_MODEL_LABEL,
)


class NewsletterAssistant(Agent):
    def __init__(self, chat_ctx: ChatContext | None = None) -> None:
        instructions = _MAIN_AGENT_PROMPT_TEMPLATE.render(
            NEWSLETTER_NAMES=NEWSLETTER_NAMES
        )

        logger.debug(instructions)

        super().__init__(
            instructions=instructions,
            chat_ctx=chat_ctx,
            tools=_ALL_TOOLS,  # type: ignore[arg-type]
            allow_interruptions=True,
        )

    async def tts_node(
        self, text: AsyncIterable[str], model_settings: ModelSettings
    ) -> AsyncIterable[AudioFrame]:
        """Normalise text before synthesis to fix common TTS mispronunciations."""

        async def _normalised() -> AsyncIterable[str]:
            async for chunk in text:
                yield normalize_for_speech(chunk)

        return Agent.default.tts_node(self, _normalised(), model_settings)

    async def on_user_turn_completed(
        self, turn_ctx: ChatContext, new_message: agents.llm.ChatMessage
    ) -> None:
        """Compress older context when it exceeds the token threshold.

        Called when the user finishes speaking, before the LLM responds.
        If the context is large, older messages are summarised via a cheap
        sub-agent LLM call and replaced with a single summary message.
        Recent messages are kept verbatim to preserve conversational flow.
        """
        items = turn_ctx.items
        total_chars = _context_chars(items)
        if total_chars <= COMPRESSION_THRESHOLD_CHARS:
            return

        n_keep = min(KEEP_RECENT_MESSAGES, len(items))
        older = items[:-n_keep] if n_keep > 0 else items
        recent = items[-n_keep:] if n_keep > 0 else []

        # Format older messages into a transcript for compression
        transcript_lines: list[str] = []
        for item in older:
            if isinstance(item, agents.llm.ChatMessage):
                role = item.role if isinstance(item.role, str) else str(item.role)
                text = item.text_content or ""
                transcript_lines.append(f"{role}: {text}")
        transcript = "\n".join(transcript_lines)

        before_chars = total_chars
        try:
            summary = await sub_agent_call(
                content=transcript,
                instruction=_COMPRESSION_PROMPT,
            )

            # Build compressed context: summary + recent messages
            new_ctx = turn_ctx.copy()
            summary_msg = agents.llm.ChatMessage(role="system", content=[summary])
            new_ctx._items = [summary_msg, *recent]  # type: ignore[assignment]

            after_chars = _context_chars(new_ctx._items)  # type: ignore[arg-type]
            logger.info(
                "Context compression: before=%d chars (~%d tok), after=%d chars (~%d tok), "
                "saved=%d chars (~%d tok), ratio=%.1fx, messages=%d->%d",
                before_chars,
                before_chars // 4,
                after_chars,
                after_chars // 4,
                before_chars - after_chars,
                (before_chars - after_chars) // 4,
                before_chars / max(after_chars, 1),
                len(older) + len(recent),
                1 + len(recent),
            )

            await self.update_chat_ctx(new_ctx)
        except Exception:
            logger.warning(
                "Context compression failed, using uncompressed", exc_info=True
            )


# Suppress noisy "no request_id provided for TTS" warning from livekit.agents.
# Kokoro TTS (via OpenAI-compatible API) doesn't set request_id, triggering this.
class _SuppressTTSRequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return "no request_id provided for TTS" not in record.getMessage()


# Prewarm VAD once at process startup so the first session has no load lag.
def prewarm(proc: JobProcess):
    logging.getLogger("livekit.agents").addFilter(_SuppressTTSRequestIdFilter())
    proc.userdata["vad"] = silero.VAD.load()
    tracing.init()


server = AgentServer(
    setup_fnc=prewarm,
    job_memory_warn_mb=1500,  # default 500; baseline ~1 GB with VAD + STT + TTS
    job_memory_limit_mb=2500,  # hard kill if leak; Docker mem_limit=3g is the last resort
)  # type: ignore[call-arg]


@server.rtc_session(agent_name="newsletter")
async def session(ctx: JobContext):
    # Use room name as session_id so the frontend can restore transcripts by room.
    session_id = ctx.room.name or ctx.job.metadata or str(uuid.uuid4())

    # Tag OTel spans with session_id so Langfuse groups traces by session
    tracing.set_session_id(session_id)

    # If this session already exists (agent rejoining after user refresh),
    # skip creating a duplicate — just continue appending turns.
    existing_turns = session_store.get_session_turns(session_id)
    is_rejoin = len(existing_turns) > 0
    if not is_rejoin:
        session_store.create_session(
            session_id,
            prompt_n_docstrings_hash=_PROMPT_HASH,
            model_config_hash=_PRIMARY_MODEL_LABEL,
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

    agent_session: AgentSession = AgentSession(
        stt=groq.STT(model="whisper-large-v3-turbo"),
        llm=llm,
        tts=build_agent_tts(),
        vad=ctx.proc.userdata["vad"],  # type: ignore[attr-defined]
    )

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

    # --- Capture tool calls ---
    @agent_session.on("function_tools_executed")
    def on_tools_executed(event) -> None:  # type: ignore[no-untyped-def]
        for call, output in event.zipped():
            session_store.append_tool_call(
                session_id=session_id,
                tool_name=call.name,
                arguments=call.arguments,
                result=(output.output[:500] if output else None),
                is_error=(output.is_error if output else False),
            )
            # Also log to turns for transcript continuity
            session_store.append_turn(
                session_id,
                "tool_call",
                f"{call.name}({call.arguments[:200] if call.arguments else ''})",
            )

    # --- Capture LLM metrics ---
    @agent_session.on("metrics_collected")
    def on_metrics(event) -> None:  # type: ignore[no-untyped-def]
        from livekit.agents.metrics.base import LLMMetrics

        metrics = event.metrics
        if not isinstance(metrics, LLMMetrics):
            return
        session_store.append_llm_event(
            session_id=session_id,
            model_label=metrics.label,
            is_fallback=(metrics.label != _PRIMARY_MODEL_LABEL),
            ttft_ms=metrics.ttft * 1000,
            total_ms=metrics.duration * 1000,
            input_tokens=metrics.prompt_tokens,
            output_tokens=metrics.completion_tokens,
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
        """Like the default callback, but tolerate non-interruptible speech."""
        try:
            await sess.interrupt()
        except RuntimeError:
            pass
        sess.generate_reply(user_input=ev.text)

    await agent_session.start(
        room=ctx.room,
        agent=NewsletterAssistant(chat_ctx=chat_ctx),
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
                    Greet the user warmly for the time of day. Mention you remember
                    past sessions. Ask: would they like to read today's newsletter,
                    or do they have a specific article in mind?
                """
                )
            )
        else:
            await agent_session.generate_reply(
                instructions=dedent(
                    """\
                    Greet the user warmly for the time of day. Mention the available
                    newsletters. Ask: would they like to read today's newsletter,
                    or do they have a specific article in mind?
                """
                )
            )

    # Fallback: if shutdown happens without idle timeout (e.g. room close),
    # still end the session and spawn summary generation.
    async def on_shutdown() -> None:
        end_session_and_summarize(session_id)

    ctx.add_shutdown_callback(on_shutdown)


if __name__ == "__main__":
    agents.cli.run_app(server)
