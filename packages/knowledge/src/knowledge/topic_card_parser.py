# src/knowledge/topic_card_parser.py
# Parse a `## Topic Card` JSON block out of the sub-agent's extraction output.
# Lenient on vocab violations (drop unknown keys, log them) and on malformed
# JSON (return empty dict) — a half-good Topic Card still helps the next
# turn; a hard failure would lose the rest of the extraction too.

import json
import logging
import re

from knowledge.topic_vocab import TOPIC_ATTRIBUTES

logger = logging.getLogger(__name__)

# Matches `## Topic Card` heading followed by either a fenced ```json block
# or a bare JSON object. Captures the JSON body.
_TOPIC_CARD_FENCED = re.compile(
    r"##\s*Topic Card\s*\n+```(?:json)?\s*\n(?P<body>.*?)\n```",
    re.DOTALL | re.IGNORECASE,
)
_TOPIC_CARD_BARE = re.compile(
    r"##\s*Topic Card\s*\n+(?P<body>\{.*?\n\})",
    re.DOTALL | re.IGNORECASE,
)


def parse_topic_card(extraction_output: str) -> dict[str, str | list[str]]:
    """Extract the Topic Card JSON object from a sub-agent extraction.

    Returns the validated card filtered to `TOPIC_ATTRIBUTES`. Returns
    `{}` (with a log line) on missing section, malformed JSON, or
    non-object root. Unknown keys are dropped + logged.
    """
    match = _TOPIC_CARD_FENCED.search(extraction_output) or _TOPIC_CARD_BARE.search(
        extraction_output
    )
    if match is None:
        return {}

    body = match.group("body").strip()
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        logger.warning("Topic Card JSON parse failed; skipping")
        return {}

    if not isinstance(parsed, dict):
        logger.warning("Topic Card root is not a JSON object; skipping")
        return {}

    out: dict[str, str | list[str]] = {}
    rejected: list[str] = []
    for k, v in parsed.items():
        if k not in TOPIC_ATTRIBUTES:
            rejected.append(k)
            continue
        out[k] = v
    if rejected:
        logger.info("Topic Card dropped unknown attributes: %s", sorted(rejected))
    return out
