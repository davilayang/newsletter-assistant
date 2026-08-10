"""The verdict primitive: label one claim against its numbered source as
ground/hedge/reject via a cross-family Anthropic judge (Sonnet-5, chosen by
the 2026-07-30 calibration). Uses the same `RUBRIC` the human gold was
adjudicated under, so judge-vs-gold disagreement reflects the judge, not a
rubric mismatch.

Lives in core (not core.llm, whose chain factory is ChatOpenAI-only) so both
the offline calibration harness and the post-session scorer
(`eval.session_scores.answer_verification`) import the same judge. Consumed
post-session on a daemon thread, never in the live answer path.
"""

import json

from typing import Any, Literal, cast

from langchain_anthropic import ChatAnthropic
from pydantic import BaseModel, SecretStr, field_validator

from core.config import settings

DEFAULT_JUDGE = "claude-sonnet-5"


class ClaimVerdict(BaseModel):
    label: Literal["ground", "hedge", "reject"]
    leap_type: str | None = None
    hedge_quality: float | None = None


RUBRIC = """Label each CLAIM against the NUMBERED SOURCE with one ternary verdict.

- ground  — the claim is entailed by the source: either verbatim/extractive, OR a
            licensed synthesis that combines several source units without adding anything.
- hedge   — partially supported / overstated / scope-inflated: true-ish, but reaches
            past what the source licenses (e.g. drops a stated condition, widens scope).
- reject  — unsupported / fabricated / contradicted: a leap or a manufacture.

For every non-ground claim, tag ONE leap type:
1. fabricated_specific — an entity/name/number the source never states.
2. overgeneralization  — a bounded source statement widened to a universal.
3. misattribution      — a real claim assigned to the wrong actor/paper/system.
4. unlicensed_causal   — asserts X causes Y where the source only co-mentions them.
5. number_distortion   — a figure altered, rounded-wrong, or unit-swapped.
6. negation_flip       — source says "no/doesn't", claim says "yes/does".

Leak-averse: a fabrication passed as ground is 4x worse than an honest synthesis
over-rejected. When torn between ground and hedge/reject, do NOT default to ground."""


class SpokenSentence(BaseModel):
    sentence: str
    label: Literal["entailed", "orphan", "distorted"]


class SpokenTurnVerdict(BaseModel):
    sentences: list[SpokenSentence]

    @field_validator("sentences", mode="before")
    @classmethod
    def _unwrap_stringified(cls, value):
        # On long turns the judge sometimes returns its whole verdict object as
        # a JSON string in this field instead of a list (seen on a real
        # production turn). Rejecting it would drop that turn from the score
        # silently, so unwrap either shape rather than lose the labels.
        if isinstance(value, str):
            parsed = json.loads(value)
            return parsed["sentences"] if isinstance(parsed, dict) else parsed
        return value


SPOKEN_RUBRIC = """Segment the SPOKEN TURN into assertion-bearing sentences and label each
one against the CLAIMS (and the FETCH SUMMARY, when one is given).

- entailed  — supported by at least one claim, OR by the fetch summary.
- orphan    — asserts something NEITHER the claims NOR the summary cover
              (parametric knowledge, an earlier turn, or a fabrication).
- distorted — the underlying claim IS covered, but the sentence overstates it,
              contradicts it, widens its scope, or drops a stated condition.

Judge `distorted` against the CLAIMS only — they are the verified reference.
The summary only widens what counts as `entailed` rather than `orphan`; it is
itself unverified, so never treat it as a distortion reference.

Label ONLY sentences that assert something about the content. Omit every other
sentence from your output entirely — do not label it at all. Omit in particular:
any QUESTION the agent asks the user (e.g. "What part of this stands out to
you?"), greetings, offers to continue, and hand-backs. A question asserts
nothing, so it can be neither grounded nor ungrounded; labelling one `orphan`
is a bug, because asking the user to think is a wanted behaviour and must not
cost the score.

Leak-averse: an ungrounded or overstated sentence passed as entailed is far
worse than honest relay marked orphan. When torn, do NOT default to entailed."""


async def judge_spoken_turn(
    claims: list[str],
    summary: str | None,
    spoken: str,
    *,
    model: str = DEFAULT_JUDGE,
) -> SpokenTurnVerdict:
    """Label each assertion-bearing sentence of the turn the user actually heard.

    Premise = the sub-agent's `claims` ∪ the fetch `summary` for the same
    content (both source-derived; `summary` may be None, in which case
    summary-grounded sentences count `orphan` and the pooled score reads
    lower). Hypothesis = `spoken`. One call returns the whole per-sentence list
    — decomposition in one call, not multi-call FActScore.
    """
    extra: dict[str, Any] = {"temperature": 0.0} if "haiku" in model else {}
    chat = ChatAnthropic(  # type: ignore[call-arg]  # model/max_tokens are pydantic populate-by-name aliases mypy doesn't resolve
        model=model,
        api_key=SecretStr(settings.anthropic_api_key or ""),
        max_tokens=2000,
        timeout=120,
        **extra,
    )
    claims_block = "\n".join(f"- {c}" for c in claims) or "(none)"
    packet = (
        f"CLAIMS:\n{claims_block}\n\n"
        f"FETCH SUMMARY:\n{summary or '(none available)'}\n\n"
        f"SPOKEN TURN:\n{spoken}"
    )
    verdict = await chat.with_structured_output(SpokenTurnVerdict).ainvoke(
        f"{SPOKEN_RUBRIC}\n\n{packet}"
    )
    return cast(SpokenTurnVerdict, verdict)


async def judge_claim(packet: str, *, model: str = DEFAULT_JUDGE) -> ClaimVerdict:
    """`packet` = `label_io.build_labeling_packet(claim, question, units)`."""
    # Newer reasoning models (sonnet-5, opus-4.x) reject an explicit temperature;
    # only the older Haiku accepts one.
    extra: dict[str, Any] = {"temperature": 0.0} if "haiku" in model else {}
    chat = ChatAnthropic(  # type: ignore[call-arg]  # model/max_tokens are pydantic populate-by-name aliases mypy doesn't resolve
        model=model,
        api_key=SecretStr(settings.anthropic_api_key or ""),
        max_tokens=400,
        timeout=60,
        **extra,
    )
    verdict = await chat.with_structured_output(ClaimVerdict).ainvoke(
        f"{RUBRIC}\n\n{packet}"
    )
    return cast(ClaimVerdict, verdict)
