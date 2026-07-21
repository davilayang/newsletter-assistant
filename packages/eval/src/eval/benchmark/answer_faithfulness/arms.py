# Runs the shipped ask_about_content answer path against the regression gold,
# normalised to ItemOutput. One subject: the production ContentAnswer schema
# (claims declared before rendered_answer — grounding-by-construction) called
# through the SAME seam prod and the verifier eval use — compose_answer_instruction
# — so the eval measures exactly what ships. No prompt fork, no arm registry:
# the answer-shape decision race is over; this is a single-subject regression floor.

from agent.tools.grounding import (
    ContentAnswer,
    build_citable_units,
    compose_answer_instruction,
)
from core.llm import call_structured

from .schema import Case, ItemOutput


def _numbered_units(case: Case) -> tuple[list[str], str]:
    units = build_citable_units(case.content_md)
    return units, "\n".join(f"[{i}] {u}" for i, u in enumerate(units))


async def run_shipped(case: Case) -> ItemOutput:
    _, numbered = _numbered_units(case)
    answer, _ = await call_structured(
        content=numbered,
        instruction=compose_answer_instruction(case.question),
        schema=ContentAnswer,
        caller_name="answer_faithfulness",
    )
    return ItemOutput(
        iid=case.row,
        rendered_answer=answer.rendered_answer,
        claims=answer.claims,
    )
