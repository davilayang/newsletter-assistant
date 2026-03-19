# src/agent/agent.py
# LiveKit voice agent — agent definition and session wiring.

import asyncio
import logging
import os
import re
import uuid

from pathlib import Path
from textwrap import dedent
from typing import AsyncIterable

import yaml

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
from livekit.agents.tts import FallbackAdapter as TTSFallbackAdapter
from livekit.plugins import groq, openai, silero
from livekit.rtc import AudioFrame

from .llm_factory import build_agent_llm, model_config
from .memory import build_chat_context, end_session_and_summarize

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# TTS text normalisation
# ---------------------------------------------------------------------------
_SPEECH_REPLACEMENTS_PATH = (
    Path(__file__).parents[4] / "config" / "speech_replacements.yaml"
)


def _load_speech_replacements() -> list[tuple[re.Pattern, str]]:
    """Load TTS normalisation rules from speech_replacements.yaml."""
    with _SPEECH_REPLACEMENTS_PATH.open() as f:
        entries = yaml.safe_load(f)
    return [(re.compile(e["pattern"]), e["replacement"]) for e in entries]


_SPEECH_REPLACEMENTS = _load_speech_replacements()


def _normalize_for_speech(text: str) -> str:
    for pattern, replacement in _SPEECH_REPLACEMENTS:
        text = pattern.sub(replacement, text)
    return text


from core.gmail.client import get_gmail_service

from .newsletters import NEWSLETTER_NAMES
from .tools import (
    fetch_listing_article,
    fetch_newsletter,
    index_content,
    list_newsletters,
    read_user_article,
    recall,
    save_note,
    set_preference,
)

# Validate Gmail auth at import time so the agent fails fast before any session starts.
# Pass interactive=False so a missing/expired token raises RuntimeError instead of
# blocking the process trying to open a browser.
get_gmail_service(interactive=False)


class NewsletterAssistant(Agent):
    def __init__(self, chat_ctx: ChatContext | None = None) -> None:
        instructions = dedent(
            f"""\
            You are a personal reading assistant for Email Newsletters. You help
            the user review and summarise what arrived in their inbox.

            Supported newsletters: {NEWSLETTER_NAMES}. Default to latest Medium.

            Usual Workflow:
            1. Call list_newsletters and present subjects and dates.
            2. Wait for user to pick an email before calling fetch_newsletter.
               - DO NOT auto-fetch.
            3. For listing-based newsletters: group article titles into broad
               themes with counts, then introduce them.
               - When user picks a theme, share shortened article titles.
               - Call fetch_listing_article when the user picks an article.
            4. For content newsletters: summarise and discuss.

            Direct URL requests:
            - If user provides an URL, call read_user_article immediately.
            - DO NOT call list_newsletters or fetch_newsletter first.

            Style:
            - Speak naturally. No markdown, bullet symbols, asterisks, or emojis
              — you are speaking, not writing.
            - Always shorten article titles to a few key words when speaking,
              e.g. "the RAG in enterprise article". Never read a full title verbatim.
            - Summaries: 2 to 3 sentences, then invite follow-up.
            - After discussions, ask if the user wants it saved to their
              knowledge base. Only call index_content if they say yes.

            Memory:
            - Call recall when the user asks about content from a previous
              session, e.g. "did we discuss", "what have I saved", "anything
              about [topic]". Do not call it for the current session.
            - A "User preferences" block may appear in your context.
              Apply every item in it — they override your defaults.
        """
        )

        logger.debug(instructions)

        super().__init__(
            instructions=instructions,
            chat_ctx=chat_ctx,
            tools=[
                list_newsletters,
                fetch_newsletter,
                fetch_listing_article,
                read_user_article,
                save_note,
                index_content,
                recall,
                set_preference,
            ],
            allow_interruptions=True,
        )

    async def tts_node(
        self, text: AsyncIterable[str], model_settings: ModelSettings
    ) -> AsyncIterable[AudioFrame]:
        """Normalise text before synthesis to fix common TTS mispronunciations."""

        async def _normalised() -> AsyncIterable[str]:
            async for chunk in text:
                yield _normalize_for_speech(chunk)

        return Agent.default.tts_node(self, _normalised(), model_settings)


# Prewarm VAD once at process startup so the first session has no load lag.
def prewarm(proc: JobProcess):
    proc.userdata["vad"] = silero.VAD.load()


server = AgentServer(setup_fnc=prewarm)  # type: ignore[call-arg]


@server.rtc_session(agent_name="newsletter")
async def session(ctx: JobContext):
    # Use room name as session_id so the frontend can restore transcripts by room.
    session_id = ctx.room.name or ctx.job.metadata or str(uuid.uuid4())

    # If this session already exists (agent rejoining after user refresh),
    # skip creating a duplicate — just continue appending turns.
    existing_turns = session_store.get_session_turns(session_id)
    is_rejoin = len(existing_turns) > 0
    if not is_rejoin:
        session_store.create_session(session_id)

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

    _tts = model_config.get("tts", {})
    _tts_fb = model_config.get("tts_fallback", {})
    _tts_url: str = os.environ.get("TTS_BASE_URL") or _tts.get("base_url", "")

    _primary_tts = openai.TTS(
        model=_tts.get("model", "gpt-4o-mini-tts"),
        voice=_tts.get("voice", "nova"),
        base_url=_tts_url or None,  # type: ignore[arg-type]
    )
    _fallback_tts = openai.TTS(
        model=_tts_fb.get("model", "gpt-4o-mini-tts"),
        voice=_tts_fb.get("voice", "nova"),
    )

    agent_session: AgentSession = AgentSession(
        stt=groq.STT(model="whisper-large-v3-turbo"),
        llm=llm,
        tts=TTSFallbackAdapter([_primary_tts, _fallback_tts]),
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

    await agent_session.start(
        room=ctx.room,
        agent=NewsletterAssistant(chat_ctx=chat_ctx),
        room_options=room_io.RoomOptions(
            audio_input=room_io.AudioInputOptions(),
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
                    Greet the user warmly for the time of day. Mention you remember past sessions.
                    Offer to load their newsletter or continue where they left off.
                """
                )
            )
        else:
            await agent_session.generate_reply(
                instructions=dedent(
                    """\
                    Greet the user warmly for the time of day, offer to load their newsletter,
                    and mention which newsletters are available.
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
