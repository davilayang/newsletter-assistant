import re

from core.prompts import get_prompt
from pydantic import BaseModel, Field

_MAX_UNIT_CHARS = 500  # a unit longer than this won't localise a citation usefully


def _window(text: str, size: int = 320) -> list[str]:
    out: list[str] = []
    cur = ""
    for w in text.split():
        if cur and len(cur) + len(w) + 1 > size:
            out.append(cur)
            cur = ""
        cur = f"{cur} {w}".strip()
    if cur:
        out.append(cur)
    return out


def build_citable_units(content_md: str) -> list[str]:
    # ponytail: naive sentence split (breaks on "Dr."/decimals — harmless for
    # citation resolution). Real prod finding (2026-07-11): caption-sourced
    # transcripts can have ~4 periods in 72KB, so sentence-split alone yields
    # giant units — any over-long unit is re-chunked into fixed word windows so
    # a citation still points at a localisable span. Ceiling: window boundaries
    # are arbitrary; upgrade to a real tokenizer only if the POC shows it costs recall.
    units: list[str] = []
    for s in re.split(r"(?<=[.!?])\s+", content_md):
        s = s.strip()
        if not s:
            continue
        units.extend(_window(s) if len(s) > _MAX_UNIT_CHARS else [s])
    return units


class Claim(BaseModel):
    text: str
    cited_indices: list[int] = Field(default_factory=list)


class ContentAnswer(BaseModel):
    rendered_answer: str = ""  # natural-prose reply — what the tool speaks
    claims: list[Claim] = Field(
        default_factory=list
    )  # evidence pointers — verified only


GroundedAnswer = ContentAnswer  # transitional alias, removed in Task B4


def answer_stats(answer: ContentAnswer, units: list[str]) -> dict:
    # Code-only structural stats — no regex, no verify_grounding reuse. The only
    # live regression signal once the lexical grounding gate is gone (codex).
    n_units = len(units)
    uncited_count = 0
    dangling_count = 0
    valid_indices: set[int] = set()
    for claim in answer.claims:
        if not claim.cited_indices:
            uncited_count += 1
            continue
        if any(i < 0 or i >= n_units for i in claim.cited_indices):
            dangling_count += 1
        valid_indices.update(i for i in claim.cited_indices if 0 <= i < n_units)
    coverage = len(valid_indices) / n_units if n_units else 0.0
    return {
        "claim_count": len(answer.claims),
        "uncited_count": uncited_count,
        "dangling_count": dangling_count,
        "coverage": coverage,
    }


def compose_answer_instruction(question: str) -> str:
    # Single source-only ask_about_content instruction: answer from source (shaped by
    # question type) AND emit the structured triple (rendered_answer + cited claims).
    # Loaded from the versioned ask_about_content family; shared by production
    # content.py and the benchmark/verifier eval so the eval measures what ships.
    body = get_prompt("ask_about_content", "current")
    return f"{body}\n\nQuestion: {question}"
