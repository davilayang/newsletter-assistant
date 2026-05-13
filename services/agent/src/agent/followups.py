# src/agent/followups.py
# Parse the `Likely follow-up questions` section out of a v3 extraction and
# publish it to the frontend over LiveKit's data channel, so the UI can
# render the questions as clickable chips below the transcript.
#
# TODO: replace the markdown-style parser below once extraction emits
# structured (JSON) output. Section-header parsing is brittle: a single
# rename in `core/extraction_prompts/v3.md` silently breaks chip rendering.
# A `followup_questions: list[str]` field on a JSON envelope removes the
# guesswork. See Wave 2 / depth-extension work.

import json
import logging
import re

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from livekit.agents import RunContext

logger = logging.getLogger(__name__)

DATA_TOPIC = "extraction.followups"

# v3 section headers — used to detect where `Likely follow-up questions`
# ends. If the v3 prompt renames or reorders sections this list needs to
# track it (or we move to structured output, see module TODO).
_V3_SECTION_HEADERS = frozenset(
    {
        "core idea",
        "what's new or non-obvious",
        "named concepts and entities",
        "likely follow-up questions",
        "mechanism, method, or approach",
        "actionable takeaways",
        "key claims with supporting data",
        "notable quotes",
        "concrete examples or use cases",
    }
)

_FOLLOWUP_HEADER = re.compile(r"^likely follow-up questions\s*:\s*(.*)$", re.IGNORECASE)
# Strip a leading list marker: "1. ", "1) ", "- ", "* ", "• ".
_BULLET_PREFIX = re.compile(r"^\s*(?:\d+[.)]\s+|[-*•]\s+)")


def _is_section_header(line: str) -> bool:
    """True if `line` opens a known v3 section (not a follow-up question itself)."""
    stripped = line.strip()
    if ":" not in stripped:
        return False
    head, _, _ = stripped.partition(":")
    return head.strip().lower() in _V3_SECTION_HEADERS


def parse_followup_questions(extraction_text: str) -> list[str]:
    """Pull the `Likely follow-up questions` lines out of a v3 extraction.

    The v3 prompt emits plain text with section headers like
    ``Likely follow-up questions: …`` followed by 4–6 question lines.
    Lines may be numbered (``1. …``), bulleted (``- …``), or bare.

    Returns an empty list if the section is absent or contains no
    parseable question lines — callers should treat that as "no chips".
    """
    if not extraction_text:
        return []

    lines = extraction_text.splitlines()
    questions: list[str] = []
    in_section = False

    for raw in lines:
        line = raw.rstrip()
        if not in_section:
            m = _FOLLOWUP_HEADER.match(line.strip())
            if m:
                in_section = True
                inline = m.group(1).strip()
                # The header sometimes carries the first question on the same
                # line (e.g. ``Likely follow-up questions: How does X work?``).
                if inline:
                    cleaned = _BULLET_PREFIX.sub("", inline).strip()
                    if cleaned:
                        questions.append(cleaned)
            continue

        # In-section: stop at the next known section header.
        if _is_section_header(line):
            break

        cleaned = _BULLET_PREFIX.sub("", line).strip()
        if cleaned:
            questions.append(cleaned)

    return questions


async def publish_followups(
    context: "RunContext", content_id: str, extraction_text: str
) -> None:
    """Parse + publish follow-up questions to the frontend, fail-soft.

    No-ops when the extraction has no follow-up section, when the room is
    unavailable (e.g. console mode), or when the publish raises. The
    main agent flow must never break because the chip channel failed.
    """
    questions = parse_followup_questions(extraction_text)
    if not questions:
        return

    try:
        room = context.session.room_io.room  # type: ignore[union-attr]
    except Exception:
        logger.debug("publish_followups: no room available, skipping")
        return

    payload = json.dumps({"content_id": content_id, "questions": questions}).encode()
    try:
        await room.local_participant.publish_data(
            payload, topic=DATA_TOPIC, reliable=True
        )
        logger.info(
            "publish_followups: sent %d question(s) for content_id=%s",
            len(questions),
            content_id,
        )
    except Exception:
        logger.warning("publish_followups: publish failed", exc_info=True)
