"""Post-session answer-verification scores for `ask_about_content`.

The judge (`core.verification.judge_statement`, Sonnet-5, calibrated leak-recall
0.94 vs the 100-statement gold) labels each drill-down statement ground/hedge/reject;
this module aggregates a session's verdicts + structural stats into the
Langfuse trust scores. Precision-first: `evidence_grounded` (1 = no fabrication
spoken as fact) is the holder score for this link, guarded by an internal
judged-coverage floor so a partial judge outage can't silently inflate it.

Input source: the statements are read from `sessions.db` `core_llm_calls` (the
full `ContentAnswer` JSON persisted per `ask_about_content` call by the
`core.llm` telemetry chokepoint) — no separate statements store. Runs post-session
as a detached job; a judge failure on one statement is skipped, never raised, so
it can't harm session teardown.
"""

import asyncio
import logging
import re

from core.grounding import ContentAnswer
from core.verification import judge_statement
from knowledge import session_store

logger = logging.getLogger(__name__)

_MARKER = re.compile(r"\[\d+\]")
_UNIT_LINE = re.compile(r"^\[(\d+)\] ", re.MULTILINE)
_JUDGE_CONCURRENCY = 8
_MAX_STATEMENTS_PER_SESSION = 60  # cap total judge spend on a pathological session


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


def _packet(statement_text: str, question: str, numbered_content: str) -> str:
    # Mirrors label_io.build_labeling_packet so the judge sees the exact packet
    # shape it was calibrated on (numbered_content IS the persisted numbered source).
    return (
        f"STATEMENT TO LABEL:\n{statement_text}\n\n"
        f"QUESTION THE STATEMENT ANSWERS:\n{question}\n\n"
        f"NUMBERED SOURCE:\n{numbered_content}"
    )


def _statements_from_rows(rows) -> tuple[list[str], list[bool]]:
    """(judge_packets, structural_clean) — one entry per statement, UNCAPPED.

    `structural_clean` is the deterministic per-statement flag (cited + in-range +
    no marker leak) over ALL statements. Capping for judge cost happens in the
    caller, never here — the structural signal is free and must cover everything.
    """
    packets: list[str] = []
    structural_clean: list[bool] = []
    for row in rows:
        try:
            answer = ContentAnswer.model_validate_json(row.output)
        except ValueError:
            continue  # legacy prose / malformed row — skip
        n_units = _n_units(row.content)
        marker_leak = bool(_MARKER.search(answer.rendered_answer))
        question = _question_from_instruction(row.instruction)
        for statement in answer.statements:
            in_range = all(0 <= i < n_units for i in statement.cited_indices)
            structural_clean.append(
                bool(statement.cited_indices) and in_range and not marker_leak
            )
            packets.append(_packet(statement.text, question, row.content))
    return packets, structural_clean


async def score_answer_verification(session_id: str, db_path=None) -> dict[str, float]:
    """Read this session's ask_about_content statements from core_llm_calls, judge
    each, and return the trust scores. Empty/legacy session → {} (post nothing).

    Structural integrity is computed over ALL statements (deterministic, independent
    of judge success). The fabrication headline is only over the statements the judge
    labelled, and is suppressed unless judged-coverage clears the floor (see
    `aggregate_verification`). The `_MAX_STATEMENTS_PER_SESSION` cap bounds judge
    spend on a pathological session — it caps the judge fan-out only, never the
    structural signal.
    """
    rows = session_store.get_core_llm_calls(
        session_id, caller_name="ask_about_content", db_path=db_path
    )
    packets, structural_clean = _statements_from_rows(rows)

    judge_packets = packets[:_MAX_STATEMENTS_PER_SESSION]
    if len(packets) > _MAX_STATEMENTS_PER_SESSION:
        logger.warning(
            "session %s: %d statements exceeds cap %d — judging first %d only "
            "(structural still covers all)",
            session_id,
            len(packets),
            _MAX_STATEMENTS_PER_SESSION,
            _MAX_STATEMENTS_PER_SESSION,
        )

    sem = asyncio.Semaphore(_JUDGE_CONCURRENCY)

    async def _label(packet: str) -> str | None:
        async with sem:
            try:
                return (await judge_statement(packet)).label
            except Exception:
                return None  # one statement's judge failure must not sink the session

    labels = await asyncio.gather(*(_label(p) for p in judge_packets))
    verdicts = [lbl for lbl in labels if lbl is not None]
    # Coverage measures judge success over the statements actually submitted, not
    # over every statement — hitting the cap is not a judge outage.
    return aggregate_verification(
        verdicts,
        structural_clean,
        n_submitted=len(judge_packets),
        session_id=session_id,
    )


_COVERAGE_FLOOR = 0.8  # below this, the fabrication headline is too partial to trust


def aggregate_verification(
    verdicts: list[str],
    structural_clean: list[bool],
    n_submitted: int | None = None,
    session_id: str = "?",
) -> dict[str, float]:
    """Build the trust scores. `structural_clean` = per-statement flag over ALL
    statements; `verdicts` = judge labels for only the statements the judge actually
    scored. `n_submitted` = how many statements were sent to the judge (defaults to
    all statements); coverage is `len(verdicts) / n_submitted` so a session that hit
    the per-session cap reads as fully-covered, not a judge outage. All scores
    are 1.0 = good.

    - `answer_structural_integrity` — deterministic clean-rate over all statements;
      posts whenever statements exist (survives a total judge outage).
    - `evidence_grounded` — 1 − reject-rate over the judged statements; the
      `statements→source` holder. SUPPRESSED below the coverage floor, because a
      fabrication rate computed on a small partial subset would silently inflate
      the trend. An empty session (no statements) posts nothing.

    Judged-coverage is computed but NOT posted: it is the suppression input, not
    a score of its own. Two logs replace it. A shortfall that CROSSES the floor
    logs at error (the holder is gone from the board that session). A shortfall
    that does not — coverage in [floor, 1.0) — logs at warning, because the
    holder still posts and nothing else would record that a statement lost its
    verdict. Without that second log the band just under full coverage is
    completely silent, which is where a judge degrading gradually would first
    show. A suppression itself stays visible on the board without any log:
    `answer_structural_integrity` posts whenever statements exist, so structural
    present + holder absent means exactly "suppressed".
    """
    scores: dict[str, float] = {}
    n_all = len(structural_clean)  # structural covers every statement → total count
    denom = n_submitted if n_submitted is not None else n_all
    if n_all:
        scores["answer_structural_integrity"] = sum(structural_clean) / n_all
        coverage = len(verdicts) / denom if denom else 0.0
        if verdicts and coverage >= _COVERAGE_FLOOR:
            reject_rate = sum(1 for v in verdicts if v == "reject") / len(verdicts)
            scores["evidence_grounded"] = 1.0 - reject_rate
            if coverage < 1.0:
                logger.warning(
                    "evidence_grounded for session %s computed on %d of %d "
                    "statements — above the %.0f%% floor, so still posted",
                    session_id,
                    len(verdicts),
                    denom,
                    _COVERAGE_FLOOR * 100,
                )
        else:
            logger.error(
                "evidence_grounded suppressed for session %s: judged %d of %d "
                "statements, below the %.0f%% coverage floor",
                session_id,
                len(verdicts),
                denom,
                _COVERAGE_FLOOR * 100,
            )
    return scores
