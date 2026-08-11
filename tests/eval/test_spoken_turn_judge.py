"""The prose→claims judge: does `judge_spoken_turn` label a spoken turn's sentences
against the sub-agent's claims + the fetch summary?

Live Anthropic call (same hard-wired ChatAnthropic + `settings.anthropic_api_key`
as `judge_claim`), so it is gated on that key — NOT on the `.env.eval`
EVAL_MODEL/EVAL_API_KEY pair the offline harnesses use.
"""

import pytest

from core.config import settings
from core.verification import judge_spoken_turn

pytestmark = pytest.mark.skipif(
    not settings.anthropic_api_key, reason="needs ANTHROPIC_API_KEY"
)


@pytest.mark.asyncio
async def test_ungrounded_sentence_is_labelled_orphan():
    # The spoken turn relays one covered claim, then adds a sentence about
    # something neither the claims nor the summary mention — the main-agent
    # drift this check exists to catch.
    claims = ["The model was trained on 12 billion tokens."]
    spoken = (
        "The model was trained on 12 billion tokens. "
        "It also beat GPT-4 on every benchmark they ran."
    )
    verdict = await judge_spoken_turn(claims, None, spoken)
    labels = {s.sentence: s.label for s in verdict.sentences}
    added = next(s for s in labels if "GPT-4" in s)
    assert labels[added] == "orphan"
