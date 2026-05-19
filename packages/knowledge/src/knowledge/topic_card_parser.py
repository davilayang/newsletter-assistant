# src/knowledge/topic_card_parser.py
# Parse a `## Topic Card` JSON block out of the sub-agent's extraction output.
# Lenient on vocab violations (drop unknown keys, log them) and on malformed
# JSON (return empty dict) — a half-good Topic Card still helps the next
# turn; a hard failure would lose the rest of the extraction too.
#
# Uses `json.JSONDecoder().raw_decode()` to find where the JSON object ends
# instead of a brace-matching regex. The real parser handles nested values,
# braces inside strings, and single-line objects that a `\n}`-anchored regex
# would silently miss.
#
# After JSON parsing + unknown-key filtering, the dict is validated against
# the `TopicCard` pydantic model — catches string-where-list / list-where-
# string drift the prior path stored verbatim into `topic_attrs` (where the
# downstream consumer then tripped over a non-string value). The
# `call_structured(schema=TopicCard)` migration that would push the schema
# enforcement back to the provider is deferred — this validation gives us
# most of the type-safety win without the second LLM call or detached-task
# complexity.

import json
import logging
import re

from pydantic import ValidationError

from knowledge.topic_vocab import TOPIC_ATTRIBUTES, TopicCard

logger = logging.getLogger(__name__)

# Locates the `## Topic Card` heading. Everything after the heading is then
# parsed as JSON (optionally inside a ```json … ``` fence).
_HEADING_RE = re.compile(r"##\s*Topic Card\s*\n+", re.IGNORECASE)
_FENCE_OPEN_RE = re.compile(r"```(?:json)?\s*\n?")


def parse_topic_card(extraction_output: str) -> dict[str, str | list[str]]:
    """Extract the Topic Card JSON object from a sub-agent extraction.

    Returns the validated card filtered to `TOPIC_ATTRIBUTES` and
    type-checked via `TopicCard`. Returns `{}` (with a log line) on
    missing section, malformed JSON, non-object root, or type-validation
    failure. Unknown keys are dropped + logged.
    """
    heading = _HEADING_RE.search(extraction_output)
    if heading is None:
        return {}

    body = extraction_output[heading.end() :].lstrip()
    fence = _FENCE_OPEN_RE.match(body)
    if fence is not None:
        body = body[fence.end() :]
    body = body.lstrip()
    if not body.startswith("{"):
        return {}

    try:
        parsed, _ = json.JSONDecoder().raw_decode(body)
    except json.JSONDecodeError:
        logger.warning("Topic Card JSON parse failed; skipping")
        return {}

    if not isinstance(parsed, dict):
        logger.warning("Topic Card root is not a JSON object; skipping")
        return {}

    # Pre-filter to known vocab. Pydantic with default `extra='ignore'`
    # would also drop unknowns silently — the explicit filter keeps the
    # "dropped <keys>" log line, which catches prompt drift early.
    known = {k: v for k, v in parsed.items() if k in TOPIC_ATTRIBUTES}
    rejected = [k for k in parsed if k not in TOPIC_ATTRIBUTES]
    if rejected:
        logger.info("Topic Card dropped unknown attributes: %s", sorted(rejected))

    try:
        card = TopicCard(**known)
    except ValidationError as exc:
        logger.warning(
            "Topic Card type validation failed; skipping. errors=%s", exc.errors()
        )
        return {}

    # `exclude_none=True` mirrors the LLM-omits-unknown convention: a
    # missing key means "no evidence", so `apply_topic_diff` writes no
    # row for it. Returning the key with `None` would force downstream
    # callers to None-check.
    return card.model_dump(exclude_none=True)
