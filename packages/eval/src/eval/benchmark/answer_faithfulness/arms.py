# Answer-generation configs scored against the regression gold, normalised to
# ArmOutput. Two slots for iterating on the shipped ask_about_content answer shape:
#
# - "C" — the currently-shipped path (agent.tools.grounding.ContentAnswer:
#   rendered_answer THEN claims).
# - "claims_first" — the candidate: an identical schema with claims declared
#   BEFORE rendered_answer. Under OpenAI strict json_schema decoding
#   (langchain-openai 1.2.1 default for gpt-4.1-mini + pydantic v2), token
#   generation follows property order, so claims are committed before the
#   narrative — the narrative is then generated conditioned on them
#   (grounding-by-construction). The only lever vs "C" is field order; same
#   instruction body, same call_structured path as prod.
#
# To A/B a future prompt/schema variant, add a third slot here and score it
# against the gold the same way. (The rejected 3-call "D" pipeline lives only
# in the decision-support record, PR #463 — not maintained here.)

from typing import Awaitable, Callable

from agent.tools.grounding import Claim, ContentAnswer, build_citable_units
from core.llm import call_structured
from core.prompts import get_prompt
from pydantic import BaseModel, Field

from .schema import ArmOutput, Case

C_INSTR = get_prompt("ask_about_content", "current")


class ClaimsFirstAnswer(BaseModel):
    claims: list[Claim] = Field(default_factory=list)
    rendered_answer: str = ""


def _numbered_units(case: Case) -> tuple[list[str], str]:
    units = build_citable_units(case.content_md)
    return units, "\n".join(f"[{i}] {u}" for i, u in enumerate(units))


async def _run_arm_c(case: Case) -> ArmOutput:
    _, numbered = _numbered_units(case)
    answer, _ = await call_structured(
        content=numbered,
        instruction=f"{C_INSTR}\n\nQuestion: {case.question}",
        schema=ContentAnswer,
        caller_name="answer_faithfulness_arm_c",
    )
    return ArmOutput(
        iid=case.row,
        arm="C",
        rendered_answer=answer.rendered_answer,
        claims=answer.claims,
    )


async def _run_arm_claims_first(case: Case) -> ArmOutput:
    _, numbered = _numbered_units(case)
    answer, _ = await call_structured(
        content=numbered,
        instruction=f"{C_INSTR}\n\nQuestion: {case.question}",
        schema=ClaimsFirstAnswer,
        caller_name="answer_faithfulness_arm_claims_first",
    )
    return ArmOutput(
        iid=case.row,
        arm="claims_first",
        rendered_answer=answer.rendered_answer,
        claims=answer.claims,
    )


ARMS: dict[str, Callable[[Case], Awaitable[ArmOutput]]] = {
    "C": _run_arm_c,
    "claims_first": _run_arm_claims_first,
}


async def run_arm(arm: str, case: Case) -> ArmOutput:
    return await ARMS[arm](case)
