"""Post-session answer-verification scores for `ask_about_content`.

The judge (`core.verification.judge_claim`, Sonnet-5, calibrated leak-recall
0.94 vs the 100-claim gold) labels each drill-down claim ground/hedge/reject;
this module aggregates a session's verdicts + structural stats into the
Langfuse trust scores. Precision-first: `answer_groundedness` (1 = no
fabrication spoken as fact) is the headline.

Input source: the claims are read from `sessions.db` `core_llm_calls` (the
full `ContentAnswer` JSON persisted per `ask_about_content` call by the
`core.llm` telemetry chokepoint) — no separate claims store. Runs post-session
as a detached job; a judge failure on one claim is skipped, never raised, so
it can't harm session teardown.
"""

import asyncio
import logging
import re

from core.grounding import ContentAnswer
from core.verification import judge_claim
from knowledge import session_store

logger = logging.getLogger(__name__)

_MARKER = re.compile(r"\[\d+\]")
_UNIT_LINE = re.compile(r"^\[(\d+)\] ", re.MULTILINE)
_JUDGE_CONCURRENCY = 8
_MAX_CLAIMS_PER_SESSION = 60  # cap total judge spend on a pathological session


def _question_from_instruction(instruction: str | None) -> str:
    # compose_answer_instruction appends exactly "\n\nQuestion: {question}" — split
    # on that literal so a user question that itself contains "Question:" is intact.
    if not instruction:
        return ""
    return instruction.rsplit("\n\nQuestion: ", 1)[-1].strip()


def _n_units(numbered_content: str) -> int:
    # format_numbered_source emits one "[i] unit" line, sequential from 0.
    idxs = [int(m) for m in _UNIT_LINE.findall(numbered_content)]
    return max(idxs) + 1 if idxs else 0


def _packet(claim_text: str, question: str, numbered_content: str) -> str:
    # Mirrors label_io.build_labeling_packet so the judge sees the exact packet
    # shape it was calibrated on (numbered_content IS the persisted numbered source).
    return (
        f"CLAIM TO LABEL:\n{claim_text}\n\n"
        f"QUESTION THE CLAIM ANSWERS:\n{question}\n\n"
        f"NUMBERED SOURCE:\n{numbered_content}"
    )


async def score_answer_verification(session_id: str, db_path=None) -> dict[str, float]:
    """Read this session's ask_about_content claims from core_llm_calls, judge
    each, and return the trust scores. Empty/legacy session → {} (post nothing).
    Structural integrity is computed over ALL claims (deterministic, independent
    of judge success); groundedness only over the claims the judge labelled."""
    rows = session_store.get_core_llm_calls(
        session_id, caller_name="ask_about_content", db_path=db_path
    )
    ctx: list[tuple[str, bool]] = []  # (judge_packet, structurally_clean)
    for row in rows:
        try:
            answer = ContentAnswer.model_validate_json(row.output)
        except ValueError:
            continue  # legacy prose / malformed row — skip
        n_units = _n_units(row.content)
        marker_leak = bool(_MARKER.search(answer.rendered_answer))
        question = _question_from_instruction(row.instruction)
        for claim in answer.claims:
            cited = bool(claim.cited_indices)
            in_range = all(0 <= i < n_units for i in claim.cited_indices)
            ctx.append(
                (
                    _packet(claim.text, question, row.content),
                    cited and in_range and not marker_leak,
                )
            )

    if len(ctx) > _MAX_CLAIMS_PER_SESSION:
        logger.warning(
            "session %s: %d claims exceeds cap %d — judging first %d only",
            session_id,
            len(ctx),
            _MAX_CLAIMS_PER_SESSION,
            _MAX_CLAIMS_PER_SESSION,
        )
        ctx = ctx[:_MAX_CLAIMS_PER_SESSION]

    sem = asyncio.Semaphore(_JUDGE_CONCURRENCY)

    async def _label(packet: str) -> str | None:
        async with sem:
            try:
                return (await judge_claim(packet)).label
            except Exception:
                return None  # one claim's judge failure must not sink the session

    labels = await asyncio.gather(*(_label(p) for p, _ in ctx))
    # Structural is deterministic over ALL claims; groundedness only over the
    # subset the judge actually labelled — so a judge outage still posts the
    # structural signal (never a groundedness computed on a partial/empty set).
    all_structural = [sc for _, sc in ctx]
    verdicts = [lbl for lbl in labels if lbl is not None]
    return aggregate_verification(verdicts, all_structural)


def aggregate_verification(
    verdicts: list[str], structural_clean: list[bool]
) -> dict[str, float]:
    """`verdicts` = judge labels (only claims the judge scored); `structural_clean`
    = per-claim flag over ALL claims. Both 1.0 = good (Langfuse convention). Each
    score is emitted only when its input is non-empty, so a judge outage still
    posts structural integrity, and an empty session posts nothing."""
    scores: dict[str, float] = {}
    if structural_clean:
        scores["answer_structural_integrity"] = sum(structural_clean) / len(
            structural_clean
        )
    if verdicts:
        reject_rate = sum(1 for v in verdicts if v == "reject") / len(verdicts)
        scores["answer_groundedness"] = 1.0 - reject_rate
    return scores
