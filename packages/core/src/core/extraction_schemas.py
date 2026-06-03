# packages/core/src/core/extraction_schemas.py
"""Pydantic schemas for the three-call extraction shape.

CROSS-REPO CONTRACT — these models are DUPLICATED in knowledge-pipeline at
``packages/domains/extraction/schemas.py``. Field-for-field mirror. Changes
must land in lockstep across both repos with coordinated CHANGELOG entries
in each. There is no shared workspace dep across the two repos (would
require a third shared repo or a path/git dep — both heavier than
duplication enforced by review + tests).

Drift detection has three layers:

1. ``tests/core/fixtures/extraction_payload_v1.json`` exists in BOTH repos
   with identical bytes. Both repos have a ``test_extraction_schema_drift.py``
   that deserialises it via the local ``ExtractionPayload.model_validate_json``.
   Any field rename or removed field on one side surfaces as a failing
   drift test on the other side immediately.
2. NA's read-time pydantic validation (``_KpQueueHandler.extract_override``
   parses kp's ``extraction_calls.output`` JSON through these models) fails
   loudly on schema drift — not silently in a fallback path.
3. Coordinated CHANGELOG entries on every schema change. Reviewers catch
   unilateral changes during cross-repo review.

Last sync: 2026-06-03 — kp commit `2318efe1` (PR #79). kp shipped the
three-call refactor end-to-end first; NA mirrors kp's `min_length=1`
constraints + the pinned drift fixture verbatim from kp's branch.
"""

from pydantic import BaseModel, Field


class TopicCard(BaseModel):
    """Structured analysis of one content item.

    Persisted to ``raw_store.topic_attrs`` via ``apply_topic_diff`` and
    injected into the voice agent's ChatContext on every turn the
    ``content_id`` is active. Produced by the ``topic_card`` LLM call
    (NA's ``extract_content`` or kp's Dagster extractor); stored as one
    row in kp's ``extraction_calls`` table with ``call_kind='topic_card'``.
    """

    extracted_title: str = Field(
        min_length=1,
        description="Short title — used as the row title in NA's content list.",
    )
    core_mechanism: str = Field(
        min_length=1,
        description=(
            "Central method/algorithm/system. One sentence, "
            "NAMED-METHOD does VERB to produce OUTCOME shape."
        ),
    )
    best_example: str = Field(
        min_length=1,
        description=(
            "Single most-specific named example. Names an org, person, "
            "or specific number."
        ),
    )
    second_example: str | None = Field(
        default=None,
        description=(
            "Optional second example; differs along at least one axis "
            "from best_example."
        ),
    )
    transferable_pattern: str = Field(
        min_length=1,
        description=(
            "Move the listener could apply outside this source's domain. "
            "Empty if it collapses to core_mechanism."
        ),
    )
    main_tension: str = Field(
        min_length=1,
        description=(
            "One trade-off, disagreement, or unresolved question from the source."
        ),
    )
    candidate_tie_backs: list[str] = Field(
        default_factory=list,
        description=(
            "Up to 4 attributed-concrete hooks — named paper/person/org "
            "with specific position."
        ),
    )


class Followups(BaseModel):
    """4–6 follow-up questions a curious reader would ask after the Topic
    Card. Surfaced as chip suggestions on the voice agent's drilldown
    turn via ``_publish_followups``. Produced by the ``followups`` LLM
    call; stored as one row in kp's ``extraction_calls`` table with
    ``call_kind='followups'``.
    """

    questions: list[str] = Field(
        min_length=4,
        max_length=6,
        description=(
            "Complete English sentences ending in `?`. Answerable from "
            "the source content (not general world knowledge). Push "
            "toward mechanism, specifics, gaps, tradeoffs, or "
            "comparisons — never restate Topic Card fields."
        ),
    )


class ExtractionPayload(BaseModel):
    """View-level composition of the three extraction call outputs.

    Reconstructed at read time from three kp ``extraction_calls`` rows
    (latest per ``call_kind``) OR composed directly from NA's local
    three-call ``extract_content``. Never serialised to disk as a single
    blob — the per-call rows on kp's side are the source of truth.
    """

    narrative_md: str = Field(
        min_length=1,
        description=(
            "Unstructured markdown — narrative call's output. What the "
            "LLM-callsite sees as the tool result."
        ),
    )
    topic_card: TopicCard
    followups: Followups
