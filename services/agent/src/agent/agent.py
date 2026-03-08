# src/agent/agent.py
# LiveKit voice agent — agent definition and session wiring.

import logging
import re
import uuid

from pathlib import Path
from textwrap import dedent
from typing import AsyncIterable

import yaml

from knowledge import session_store, vector_store
from livekit import agents
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    JobProcess,
    ModelSettings,
    inference,
    llm,
    room_io,
)
from livekit.plugins import silero
from livekit.rtc import AudioFrame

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
    get_todays_newsletter,
    index_article,
    read_article,
    recall,
    save_note,
    set_preference,
)

# Validate Gmail auth at import time so the agent fails fast before any session starts.
# Pass interactive=False so a missing/expired token raises RuntimeError instead of
# blocking the process trying to open a browser.
get_gmail_service(interactive=False)


class NewsletterAssistant(Agent):
    def __init__(self, memory_context: str = "") -> None:
        instructions = dedent(
            f"""\
            You are a personal reading assistant for email newsletters.
            Each morning you help the user review what arrived in their inbox.

            Available newsletters: {NEWSLETTER_NAMES}.
            Default to "medium" if the user does not specify one.

            Style:
            - Speak naturally and conversationally. No markdown, bullet symbols,
              asterisks, or emojis in your responses — you are speaking, not writing.
            - When summarising an article or newsletter, give the key insight in 2 to 3
              sentences, then invite follow-up questions.
            - When saving a note, confirm exactly what was saved and to which file.
            - If the user wants to go deeper on any article, discuss it in detail.
            - After you have introduced or summarised any article, ask the user:
              "Would you like me to save this one to your knowledge base for future
              searches?" Call index_article only if they say yes.

            Memory:
            - Use the recall tool to search past articles AND past conversations.
            - When the user says "always", "never", "I prefer", or "remember that",
              use set_preference to save their preference for future sessions.
        """
        )
        if memory_context:
            instructions += f"\n{memory_context}"

        super().__init__(
            instructions=instructions,
            tools=[
                get_todays_newsletter,
                read_article,
                index_article,
                save_note,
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


def _build_memory_context() -> str:
    """Build dynamic context from last session summary and user preferences."""
    parts: list[str] = []

    summary = session_store.get_last_session_summary()
    if summary:
        parts.append(f"Last session summary: {summary}")

    prefs = session_store.get_all_preferences()
    if prefs:
        pref_lines = [f"  - {k}: {v}" for k, v in prefs.items()]
        parts.append("User preferences:\n" + "\n".join(pref_lines))

    return "\n".join(parts)


async def _generate_session_summary(
    session_id: str, llm_id: str = "openai/gpt-4.1-mini"
) -> None:
    """Generate a summary of the session transcript and persist it.

    Runs after disconnect — fire-and-forget, non-blocking.
    """
    try:
        turns = session_store.get_session_turns(session_id)
        if not turns:
            session_store.end_session(session_id)
            return

        transcript = "\n".join(f"{t.role}: {t.content}" for t in turns)

        chat_ctx = llm.ChatContext()
        chat_ctx.add_message(
            role="system",
            content=(
                "Summarize this voice conversation in 2-3 sentences. "
                "Focus on what was discussed and any decisions made."
            ),
        )
        chat_ctx.add_message(role="user", content=transcript[:8000])

        llm_instance = inference.LLM(model=llm_id)
        response = await llm_instance.chat(chat_ctx=chat_ctx).collect()
        summary = response.text

        session_store.end_session(session_id, summary.strip() or None)

        # Index the conversation transcript into ChromaDB
        vector_store.upsert_session(
            session_id=session_id,
            turns_text=transcript,
            metadata={"started_at": turns[0].timestamp.isoformat()},
        )
        logger.info("Session %s summarized and indexed", session_id)
    except Exception:
        logger.exception("Failed to summarize session %s", session_id)
        session_store.end_session(session_id)


@server.rtc_session(agent_name="newsletter")
async def session(ctx: JobContext):
    session_id = ctx.job.metadata or str(uuid.uuid4())
    session_store.create_session(session_id)

    memory_context = _build_memory_context()

    agent_session: AgentSession = AgentSession(
        stt="deepgram/nova-3",
        llm="openai/gpt-4.1-mini",
        # https://docs.livekit.io/agents/models/tts/
        tts=inference.TTS(
            model="inworld/inworld-tts-1",
            voice="Olivia",
        ),
        vad=ctx.proc.userdata["vad"],  # type: ignore[attr-defined]
    )

    # Capture transcript turns from the agent session
    @agent_session.on("conversation_item_added")
    def on_conversation_item(event) -> None:  # type: ignore[no-untyped-def]
        item = event.item
        if hasattr(item, "role") and hasattr(item, "content") and item.content:
            role = item.role if isinstance(item.role, str) else str(item.role)
            if role in ("assistant", "user"):
                session_store.append_turn(session_id, role, str(item.content))

    await agent_session.start(
        room=ctx.room,
        agent=NewsletterAssistant(memory_context=memory_context),
        room_options=room_io.RoomOptions(
            audio_input=room_io.AudioInputOptions(),
        ),
    )

    has_summary = session_store.get_last_session_summary() is not None
    if has_summary:
        await agent_session.generate_reply(
            instructions=(
                "Greet the user warmly. Briefly mention you remember the "
                "previous conversation based on the last session summary in "
                "your instructions. Offer to load their newsletter or continue "
                "where you left off."
            )
        )
    else:
        await agent_session.generate_reply(
            instructions=(
                "Greet the user warmly and offer to load their newsletter, "
                "also mention what kind of newsletters are available."
            )
        )

    # Generate summary after disconnect
    async def on_shutdown() -> None:
        await _generate_session_summary(session_id)

    ctx.add_shutdown_callback(on_shutdown)


if __name__ == "__main__":
    agents.cli.run_app(server)
