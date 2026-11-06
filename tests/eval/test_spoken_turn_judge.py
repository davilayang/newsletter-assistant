"""The prose→statements judge: does `judge_spoken_turn` label a spoken turn's sentences
against the sub-agent's statements + the extraction narrative?

Live Anthropic call (same hard-wired ChatAnthropic + `settings.anthropic_api_key`
as `judge_statement`), so it is gated on that key — NOT on the `.env.eval`
EVAL_MODEL/EVAL_API_KEY pair the offline harnesses use.
"""

import pytest

from core.config import settings
from core.verification import judge_spoken_turn

pytestmark = [
    pytest.mark.eval,
    pytest.mark.skipif(
        not settings.anthropic_api_key, reason="needs ANTHROPIC_API_KEY"
    ),
]


@pytest.mark.asyncio
async def test_ungrounded_sentence_is_labelled_orphan():
    # The spoken turn relays one covered statement, then adds a sentence about
    # something neither the statements nor the narrative mention — the main-agent
    # drift this check exists to catch.
    statements = ["The model was trained on 12 billion tokens."]
    segments = [
        "The model was trained on 12 billion tokens.",
        "It also beat GPT-4 on every benchmark they ran.",
    ]
    verdict = await judge_spoken_turn(statements, None, segments)
    assert [s.label for s in verdict.sentences] == ["entailed", "orphan"]


@pytest.mark.asyncio
async def test_narrative_only_support_is_labelled_apart_from_claim_support():
    # The extraction narrative is unverified, so a segment only it can back is not the
    # same result as one a source-checked statement backs — the agent drifting from
    # statements onto narrative text is a real degradation, and a single `entailed`
    # label would hide it.
    statements = ["The model was trained on 12 billion tokens."]
    narrative = "The team also open-sourced the tokenizer under Apache 2.0."
    segments = [
        "The model was trained on 12 billion tokens.",
        "They open-sourced the tokenizer under Apache 2.0.",
    ]
    verdict = await judge_spoken_turn(statements, narrative, segments)
    assert [s.label for s in verdict.sentences] == ["entailed", "entailed_by_narrative"]


@pytest.mark.asyncio
async def test_every_segment_gets_exactly_one_label():
    # Segmentation is the caller's, not the judge's: a reply that skips a
    # segment would shrink the denominator and raise the score, so the contract
    # is one label per segment, in order — including for the question, which
    # gets `not_assertion` rather than being dropped.
    statements = ["Retrieval is chunk-based."]
    segments = [
        "Retrieval is chunk-based.",
        "What part of that stands out to you?",
    ]
    verdict = await judge_spoken_turn(statements, None, segments)
    assert len(verdict.sentences) == 2
    assert verdict.sentences[1].label == "not_assertion"
