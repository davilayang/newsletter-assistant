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

from typing import Any, Literal, cast

from langchain_anthropic import ChatAnthropic
from pydantic import BaseModel, SecretStr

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
