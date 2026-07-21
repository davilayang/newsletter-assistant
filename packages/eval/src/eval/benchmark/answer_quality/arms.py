# Arm registry for the answer-quality gold: three variants of the
# ask_about_content answer-generation call, normalised to ArmOutput.
#
# - "C" — the shipped path (agent.tools.grounding.ContentAnswer:
#   rendered_answer THEN claims).
# - "claims_first" — THE FLIP under test: an identical schema with claims
#   declared BEFORE rendered_answer. Under OpenAI strict json_schema decoding
#   (langchain-openai 1.2.1 default for gpt-4.1-mini + pydantic v2), token
#   generation follows property order, so claims are committed before the
#   narrative — the narrative is then generated conditioned on them
#   (grounding-by-construction). The only lever vs "C" is field order; same
#   instruction body, same call_structured path as prod.
# - "D" — the 3-call pipeline (plan sub-questions -> recall-max evidence
#   extraction -> capped compose). Schemas/instructions ported verbatim from
#   the exploratory scratchpad runner that produced the arm-selection data
#   this gold is built to judge. D's known failure mode is manufacturing a
#   "yes" on negative-polarity probes (over-recall without a refusal check).

from typing import Awaitable, Callable

from agent.tools.grounding import Claim, ContentAnswer, build_citable_units
from core.llm import call_structured
from core.prompts import get_prompt
from pydantic import BaseModel, Field

from .schema import ArmOutput, Case

MODEL = "gpt-4.1-mini"  # matches the shipped Arm C call; call_structured resolves the actual chain/model internally, this is documentation of what's pinned.

C_INSTR = get_prompt("ask_about_content", "current")


class ClaimsFirstAnswer(BaseModel):
    claims: list[Claim] = Field(default_factory=list)
    rendered_answer: str = ""


class SubQ(BaseModel):
    id: int
    text: str
    priority: str = "must"


class Plan(BaseModel):
    subquestions: list[SubQ] = Field(default_factory=list)
    target_sentences: int = 5


class EvItem(BaseModel):
    text: str
    subquestion_id: int = 0
    kind: str = "direct"
    cited_indices: list[int] = Field(default_factory=list)


class Slate(BaseModel):
    items: list[EvItem] = Field(default_factory=list)
    unsupported_subquestion_ids: list[int] = Field(default_factory=list)


class Composed(BaseModel):
    rendered_answer: str = ""
    uncovered_parts: list[str] = Field(default_factory=list)


PLAN_INSTR = """Break the question into sub-questions (id, text, priority must/nice). Set target_sentences = how many sentences a good SHORT SPOKEN answer needs (voice; keep <=6)."""
EXTRACT_INSTR = """Gather evidence from source ONLY to answer these sub-questions. For EVERY supportable point emit one atomic item (text, subquestion_id, kind direct/composed, cited_indices). Maximise recall, don't skip to be brief. List unsupported_subquestion_ids for parts the source doesn't answer."""
COMPOSE_INSTR = """Write the SPOKEN answer from the evidence slate ONLY. Only things in the items, cover every 'must' with evidence, ~target_sentences long, natural prose, no [i] markers. Name any uncovered requested part briefly + in uncovered_parts."""


def _numbered_units(case: Case) -> tuple[list[str], str]:
    units = build_citable_units(case.content_md)
    return units, "\n".join(f"[{i}] {u}" for i, u in enumerate(units))


async def _run_arm_c(case: Case) -> ArmOutput:
    _, numbered = _numbered_units(case)
    answer, _ = await call_structured(
        content=numbered,
        instruction=f"{C_INSTR}\n\nQuestion: {case.question}",
        schema=ContentAnswer,
        caller_name="answer_quality_arm_c",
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
        caller_name="answer_quality_arm_claims_first",
    )
    return ArmOutput(
        iid=case.row,
        arm="claims_first",
        rendered_answer=answer.rendered_answer,
        claims=answer.claims,
    )


async def _run_arm_d(case: Case) -> ArmOutput:
    _, numbered = _numbered_units(case)
    plan, _ = await call_structured(
        content=case.question,
        instruction=PLAN_INSTR,
        schema=Plan,
        caller_name="answer_quality_arm_d_plan",
    )
    subq_block = "\n".join(f"{s.id} [{s.priority}] {s.text}" for s in plan.subquestions)
    slate, _ = await call_structured(
        content=numbered,
        instruction=f"{EXTRACT_INSTR}\n\nSub-questions:\n{subq_block}",
        schema=Slate,
        caller_name="answer_quality_arm_d_extract",
    )
    cap = min(plan.target_sentences or 5, 6)
    compose_input = (
        f"Question: {case.question}\ntarget_sentences: {cap}\nSub-questions:\n{subq_block}\n"
        f"Unsupported ids: {slate.unsupported_subquestion_ids}\nSlate:\n"
        + "\n".join(
            f"- (sq{e.subquestion_id} {e.kind} {e.cited_indices}) {e.text}"
            for e in slate.items
        )
    )
    composed, _ = await call_structured(
        content=compose_input,
        instruction=COMPOSE_INSTR,
        schema=Composed,
        caller_name="answer_quality_arm_d_compose",
    )
    claims = [Claim(text=e.text, cited_indices=e.cited_indices) for e in slate.items]
    return ArmOutput(
        iid=case.row,
        arm="D",
        rendered_answer=composed.rendered_answer,
        claims=claims,
    )


ARMS: dict[str, Callable[[Case], Awaitable[ArmOutput]]] = {
    "C": _run_arm_c,
    "claims_first": _run_arm_claims_first,
    "D": _run_arm_d,
}


async def run_arm(arm: str, case: Case) -> ArmOutput:
    return await ARMS[arm](case)
