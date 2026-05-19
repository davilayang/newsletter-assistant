# src/knowledge/topic_vocab.py
# Controlled vocabulary for per-content Topic Card attributes (long-format
# rows in `topic_attrs`). Extension trigger differs from PROFILE_ATTRIBUTES:
# extraction-prompt evolution (v4 → v5 → v6). Add a key here when a new
# prompt revision consistently emits it AND the experiment validates it.
#
# `candidate_tie_backs` is JSON-encoded list in v1; split into per-row
# entries in a future version only if cross-content tie-back queries
# warrant it.

from pydantic import BaseModel, Field

TOPIC_ATTRIBUTES: set[str] = {
    "title",
    "core_mechanism",
    "best_example",
    "second_example",
    "main_tension",
    "transferable_pattern",
    "candidate_tie_backs",
}


class TopicCard(BaseModel):
    """Typed shape of the extracted Topic Card.

    Used by `topic_card_parser.parse_topic_card` as a post-parse
    validation layer over the JSON the sub-agent emits. All fields are
    optional — the v4 extraction prompt explicitly tells the LLM to
    omit any key it cannot fill from the source.

    Persistence (`apply_topic_diff`) writes one `topic_attrs` row per
    (attribute, non-empty value); omitted keys mean "no evidence",
    which is why we round-trip through `model_dump(exclude_none=True)`
    rather than emitting `None` placeholders.

    This is the lightweight type-safety step toward a future
    `call_structured(schema=TopicCard)` migration; the validation
    catches LLM-shape drift (string-where-list, list-where-string)
    that the prior pre-validation parser silently passed through.
    """

    title: str | None = None
    core_mechanism: str | None = None
    best_example: str | None = None
    second_example: str | None = None
    main_tension: str | None = None
    transferable_pattern: str | None = None
    candidate_tie_backs: list[str] | None = Field(default=None)
