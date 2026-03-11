# src/agent/agent.py
# LiveKit voice agent — agent definition and session wiring.

import logging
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
from livekit.plugins import groq, openai, silero
from livekit.rtc import AudioFrame

from .memory import build_chat_context, generate_session_summary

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
    fetch_newsletter,
    index_content,
    list_newsletters,
    read_listing_content,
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
            You are a personal reading assistant for email newsletters.
            You help the user review what arrived in their inbox.

            Available newsletters: {NEWSLETTER_NAMES}.
            Default to "medium" and latest one if the user does not specify one.

            Workflow:
            1. Use list_newsletters to show relevant emails.
               Present the subjects and dates briefly.
            2. Automatically fetch the latest email with fetch_newsletter
               (using its message ID and source key), unless the user asks
               for a different one.
            3. For listing-based newsletters (e.g. Medium), fetch_newsletter
               returns article listings. Use read_listing_content to fetch
               and discuss individual articles.
            4. For content newsletters (e.g. The Batch), fetch_newsletter
               returns the full content directly — summarise and discuss.

            Style:
            - Speak naturally and conversationally. No markdown, bullet symbols,
              asterisks, or emojis in your responses — you are speaking, not writing.
            - When summarising an article or newsletter, give the key insight in
              2 to 3 sentences, then invite follow-up questions.
            - When saving a note, confirm exactly what was saved and to which file.
            - When user requests to dive deeper on any article, fetch the content
              with read_listing_content, and discuss in detail. If full content is not
              available, always alert the user.
            - After discussing about any article in length, ask user: "Would you
              like me to save this one to your knowledge base for future searches?"
              Call index_content only if they say yes.

            Memory:
            - Use the recall tool to search past articles AND past conversations.
            - When user says "always", "never", "I prefer", or "remember that",
              use set_preference to save their preference for future sessions.
        """
        )

        logger.debug(instructions)

        super().__init__(
            instructions=instructions,
            chat_ctx=chat_ctx,
            tools=[
                list_newsletters,
                fetch_newsletter,
                read_listing_content,
                index_content,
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


@server.rtc_session(agent_name="newsletter")
async def session(ctx: JobContext):
    session_id = ctx.job.metadata or str(uuid.uuid4())
    session_store.create_session(session_id)

    chat_ctx = build_chat_context()

    agent_session: AgentSession = AgentSession(
        stt=groq.STT(model="whisper-large-v3"),
        llm=openai.LLM(model="gpt-4.1-mini"),
        tts=openai.TTS(model="gpt-4o-mini-tts", voice="shimmer"),
        # Previously: groq.TTS(model="canopylabs/orpheus-v1-english", voice="diana")
        # Switched to OpenAI to avoid Groq TTS rate limits (429 Too Many Requests)
        # Ref: https://developers.openai.com/api/docs/guides/text-to-speech/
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

    await agent_session.start(
        room=ctx.room,
        agent=NewsletterAssistant(chat_ctx=chat_ctx),
        room_options=room_io.RoomOptions(
            audio_input=room_io.AudioInputOptions(),
        ),
    )

    has_history = session_store.get_last_session_summary() is not None
    if has_history:
        await agent_session.generate_reply(
            instructions=dedent(
                """\
                Greet the user warmly according to current time. Briefly mention you
                remember the previous conversation based on the session summaries.
                Offer to load their newsletter or continue where you left off."
            """
            )
        )
    else:
        await agent_session.generate_reply(
            instructions=dedent(
                """\
                Greet the user warmly according to current time and offer to
                load their newsletter, also mention what kind of newsletters
                are available.
            """
            )
        )

    # Generate summary after disconnect
    async def on_shutdown() -> None:
        await generate_session_summary(session_id)

    ctx.add_shutdown_callback(on_shutdown)


if __name__ == "__main__":
    agents.cli.run_app(server)
