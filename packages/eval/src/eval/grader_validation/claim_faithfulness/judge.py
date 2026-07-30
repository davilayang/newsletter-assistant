"""The verdict primitive: label one claim against its numbered source as
ground/hedge/reject via a cross-family Anthropic judge (Sonnet-5, chosen by
the 2026-07-30 calibration). Uses the same `RUBRIC` the human gold was
adjudicated under, so judge-vs-gold disagreement reflects the judge, not a
rubric mismatch.

Isolated here for the calibration harness — not yet wired into core.llm
(whose chain factory is ChatOpenAI-only). Production wiring is the next step.
"""

from typing import Any, cast

from core.config import settings
from langchain_anthropic import ChatAnthropic
from pydantic import SecretStr

from .label_io import RUBRIC
from .schema import ClaimVerdict

DEFAULT_JUDGE = "claude-sonnet-5"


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
