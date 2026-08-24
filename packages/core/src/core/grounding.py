import re

from pydantic import BaseModel, Field

from core.prompts import get_prompt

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


class Statement(BaseModel):
    """One factual assertion the answer makes, with the source units it cites.

    Question-scoped and ephemeral: produced per `ask_about_content` call and
    written only as telemetry. Deliberately NOT called `Claim` — that word names
    knowledge-pipeline's durable, content-scoped object, extracted at ingest and
    accumulated into entity wiki pages. Sharing the word across the two repos
    would flatten an agent-generated assertion into a source-authored one.
    """

    text: str
    cited_indices: list[int] = Field(default_factory=list)


class ContentAnswer(BaseModel):
    # Field order is load-bearing: under OpenAI strict json_schema decoding the
    # model generates properties in declaration order, so declaring statements
    # FIRST forces it to commit cited source pointers before writing the spoken
    # reply — the narrative is then generated conditioned on the statements
    # (grounding-by-construction). The reorder also changes model_dump() /
    # JSON-schema key order — that reorder IS the lever (the structured-output
    # call emits properties in this order) — but no code consumer depends on key
    # order; every reader accesses fields by name.
    statements: list[Statement] = Field(
        default_factory=list
    )  # source pointers — committed first; traced to Langfuse, not spoken, not gated
    rendered_answer: str = ""  # natural-prose reply — what the tool speaks


def answer_stats(answer: ContentAnswer, units: list[str]) -> dict:
    # Code-only structural stats — no regex, no verify_grounding reuse. The only
    # live regression signal once the lexical grounding gate is gone (codex).
    n_units = len(units)
    uncited_count = 0
    dangling_count = 0
    valid_indices: set[int] = set()
    for statement in answer.statements:
        if not statement.cited_indices:
            uncited_count += 1
            continue
        if any(i < 0 or i >= n_units for i in statement.cited_indices):
            dangling_count += 1
        valid_indices.update(i for i in statement.cited_indices if 0 <= i < n_units)
    coverage = len(valid_indices) / n_units if n_units else 0.0
    return {
        "statement_count": len(answer.statements),
        "uncited_count": uncited_count,
        "dangling_count": dangling_count,
        "coverage": coverage,
    }


def compose_answer_instruction(question: str) -> str:
    # Single source-only ask_about_content instruction: answer from source (shaped by
    # question type) AND emit the structured triple (rendered_answer + cited statements).
    # Loaded from the versioned ask_about_content family; shared by production
    # content.py and the benchmark/verifier eval so the eval measures what ships.
    body = get_prompt("ask_about_content", "current")
    return f"{body}\n\nQuestion: {question}"
