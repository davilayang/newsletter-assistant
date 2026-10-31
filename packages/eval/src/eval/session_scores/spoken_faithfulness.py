"""The `prose→statements` check for `ask_about_content`: is the turn the user
actually HEARD a faithful projection of the statements the sub-agent committed?

The sibling `statements→source` check (`answer_verification`) asks whether those
statements are grounded in the fetched article. This module checks the next link — the main agent rephrases the tool result
before TTS, and that rephrasing can add ungrounded material (orphan) or
overstate a covered statement (distorted). Posts one observe-only score,
`spoken_faithful` = backed / assertion-bearing segments, pooled over every
drill-down turn in the session; 1.0 = every spoken assertion cleanly backed.

The shape, end to end: each `ask_about_content` statements row is bound to the tool
call that returned it (consuming each call once), the turn it was spoken in is
found in the event timeline, that turn is split into segments HERE — not by the
judge, which would otherwise own its own denominator — and judged against every
statement established about the same article so far in the session, plus the
extraction narrative. Every eligible turn must come back judged or the session posts nothing:
a judge outage is a measurement failure, not an agent failure. Each verdict is
persisted so a dip names the sentence that caused it.

There is no FK between a statements row (`core_llm_calls`) and the spoken turn
(`events`), so the join is made at score time on the `rendered_answer` string,
which is stored verbatim on both sides (`core_llm_calls.output` and
`tool_calls.result`).
"""

import json
import logging

from core.extraction_format import wrap_untrusted
from core.grounding import ContentAnswer, build_citable_units
from core.verification import (
    SPOKEN_RUBRIC,
    judge_spoken_turn,
    resolve_runtime_judge,
)
from knowledge import session_store
from knowledge.session_store import ToolCallRow

logger = logging.getLogger(__name__)

# `ask_about_content` speaks this filler before the sub-agent runs
# (`agent/tools/content.py`). It is recorded as an assistant_msg whose seq can
# land either side of the tool_result (LiveKit records it async), and a user
# interruption can truncate it — so it is skipped by prefix, not by position.
_FILLER_PREFIX = "Let me look that up in the"

# Both count clean in the posted score. `entailed_by_narrative` is split out
# only so the substitution is visible in the verdicts: the extraction narrative
# is itself unverified, so an agent drifting off source-checked statements onto
# narrative text is a real degradation — one that a single `entailed` label would hide.
# Keeping it in the numerator holds the trend continuous across this change.
_CLEAN_LABELS = frozenset({"entailed", "entailed_by_narrative"})


def aggregate_spoken(labels: list[str]) -> dict[str, float]:
    """Pool per-sentence labels across ALL drill-down turns in the session into
    the single `spoken_faithful` rate (mirrors the statements→source check pooling every statement,
    rather than macro-averaging per call). 1.0 = good.

    `entailed / n` collapses coverage and faithfulness into one number: an
    orphan (asserts what neither the statements nor the extraction narrative cover)
    and a
    distortion (overstates a covered statement) both cost the same. The
    orphan-vs-distorted split is not posted — it stays in the per-sentence
    verdict, read on a dip to tell the two bugs apart.

    `not_assertion` segments (questions back to the user, greetings, hand-backs)
    leave the denominator entirely: they assert nothing, so they can be neither
    grounded nor ungrounded, and counting them would make asking the user to
    think — the wanted behaviour — cost the score. No assertion-bearing segments
    at all → post nothing, so a silent session can't dilute the trend.
    """
    assertions = [label for label in labels if label != "not_assertion"]
    if not assertions:
        return {}
    clean = sum(1 for label in assertions if label in _CLEAN_LABELS)
    return {"spoken_faithful": clean / len(assertions)}


def pair_rows_to_calls(
    rows, tool_calls
) -> list[tuple[ContentAnswer, ToolCallRow | None]]:
    """Bind each statements row to the tool call that returned it, consuming each
    call at most once.

    The join key is the `rendered_answer` string (stored verbatim on both
    sides), and two calls in one session CAN return byte-identical text — a
    repeated question, or a terse answer that collapses to the same wording.
    Matching by text alone would then bind both rows to the first call, so the
    second delivery is never checked and the first is counted twice. Rows and
    calls are both in insertion order, so consuming each call once pairs them in
    the order they happened. `None` = no surviving call for this row (legacy or
    malformed); the caller skips it.
    """
    used: set[int] = set()
    pairs: list[tuple[ContentAnswer, ToolCallRow | None]] = []
    for row in rows:
        try:
            answer = ContentAnswer.model_validate_json(row.output)
        except ValueError:
            continue  # legacy prose / malformed row
        call = _matching_call(answer.rendered_answer, tool_calls, used)
        if call is not None:
            used.add(call.id)
        pairs.append((answer, call))
    return pairs


def spoken_turn_for_call(call, events) -> str | None:
    """The spoken text that delivered this `ask_about_content` call's answer.

    Takes the first non-filler `assistant_msg` after the call's `tool_result`
    event. None when the answer was never spoken (fully interrupted turn) —
    such a call is skipped, not scored.
    """
    if call is None:
        return None
    result_event = next(
        (e for e in events if e.type == "tool_result" and e.tool_call_ref == call.id),
        None,
    )
    if result_event is None:
        return None
    for event in sorted(events, key=lambda e: e.seq):
        if (
            event.seq > result_event.seq
            and event.type == "assistant_msg"
            # Sub-agent turns (agent="coach") share this timeline but are not
            # the answer this call produced — judging one against these statements
            # would score the wrong utterance.
            and event.agent is None
            and not (event.content or "").startswith(_FILLER_PREFIX)
        ):
            return event.content
    return None


def _matching_call(rendered_answer: str, tool_calls, used: set[int]):
    return next(
        (
            t
            for t in tool_calls
            if t.tool_name == "ask_about_content"
            # Older tool_calls rows hold the bare text, current ones the wrapped.
            and t.result in (rendered_answer, wrap_untrusted(rendered_answer))
            and t.id not in used
        ),
        None,
    )


def _statements_so_far(pairs, content_id: str | None) -> list[str]:
    """Every statement established about this article so far in the session — the
    statements of `pairs`' last entry plus those of all earlier drill-downs on the
    same `content_id`.

    A later answer routinely carries forward what an earlier one established, so
    judging a turn against only its own call's statements marks that sentence
    `orphan` by construction — a false-positive class that grows with session
    depth. The union stops at the turn being judged (a later answer cannot have
    grounded an earlier utterance, and including it would only mask real
    orphans) and never crosses `content_id`, so a cross-article confusion stays
    visible.
    """
    return [
        c.text
        for answer, call in pairs
        if call is not None and call.content_id == content_id
        for c in answer.statements
    ]


def _extraction_narrative(content_id: str | None, tool_calls) -> str | None:
    """The extraction narrative the agent already had for this content: the
    result of the `fetch_*` tool call that opened the same `content_id`.

    Widens the judge's premise beyond the drill-down statements, because a spoken
    sentence grounded in that narrative is not a hallucination — judging
    against statements alone would mark it `orphan` and make the score read noise.
    None when the content was never fetched in this session (statements-only
    premise; the score then reads lower for narrative-grounded sentences).
    """
    if not content_id:
        return None
    return next(
        (
            t.result
            for t in tool_calls
            if t.tool_name.startswith("fetch_") and t.content_id == content_id
        ),
        None,
    )


def _check_alignment(verdict, segments: list[str]) -> None:
    """Raise unless the verdict labels exactly these segments, in this order.

    The scorer segments the turn and the judge is asked to echo each segment
    back beside its label, so both halves of that contract are checkable. A
    missing label would shrink the denominator and RAISE the score; a full set
    of labels attached to the wrong segments scores a plausible-looking number
    off a wrong alignment. Neither is a passing turn — the caller drops it, and
    the coverage floor then suppresses the session.

    Compared on collapsed whitespace and case, since a model echoing text back
    routinely re-spaces or re-cases it without changing which segment it meant.
    """
    if len(verdict.sentences) != len(segments):
        raise ValueError(
            f"judge returned {len(verdict.sentences)} labels for "
            f"{len(segments)} segments"
        )
    for i, (labelled, segment) in enumerate(zip(verdict.sentences, segments)):
        if _normalise(labelled.sentence) != _normalise(segment):
            raise ValueError(
                f"judge label {i} echoes {labelled.sentence!r}, "
                f"not its segment {segment!r}"
            )


def _normalise(text: str) -> str:
    return " ".join(text.split()).casefold()


def _persist_verdict(
    session_id, statements, narrative, segments, verdict, db_path
) -> None:
    """Store one judged turn — premise in, labels out — as a `core_llm_calls`
    row so a dip is diagnosable without re-running the judge.

    The posted score is a single scalar, so without this the per-segment labels
    live only for the duration of the process that computed them: you can
    see the number fall and not which sentence caused it. Written directly
    rather than through the `core.llm` telemetry chokepoint because the judge is
    a hard-wired cross-family Anthropic call that deliberately bypasses that
    chain, and because this scorer's `db_path` (a fixture DB under test) must be
    the one written to.

    Never raises: a failed bookkeeping write must not lose a turn that was
    successfully judged.
    """
    try:
        session_store.append_core_llm_call(
            session_id=session_id,
            caller_name="spoken_turn_judge",
            instruction=SPOKEN_RUBRIC,
            content=json.dumps(
                {"statements": statements, "narrative": narrative, "segments": segments}
            ),
            output=verdict.model_dump_json(),
            model_label=f"anthropic/{resolve_runtime_judge()}",
            schema_name="SpokenTurnVerdict",
            db_path=db_path,
        )
    except Exception:
        logger.warning(
            "failed to persist spoken-turn verdict for session %s",
            session_id,
            exc_info=True,
        )


async def score_spoken_faithfulness(session_id: str, db_path=None) -> dict[str, float]:
    """Judge every `ask_about_content` answer's spoken delivery in this session
    and pool the per-sentence labels into `spoken_faithful`.

    Answers that were never spoken (interrupted) are not eligible — nothing was
    heard, so there is nothing to verify. Of the eligible turns, EVERY one must
    be judged for the score to post: a judge outage is a measurement failure,
    not an agent failure, and pooling the survivors would attribute our
    infrastructure problem to the agent. Below the floor the session posts
    nothing and logs at error. This runs post-session off the teardown path and
    must never raise. Empty/legacy session → {} (post nothing).
    """
    rows = session_store.get_core_llm_calls(
        session_id, caller_name="ask_about_content", db_path=db_path
    )
    if not rows:
        return {}
    tool_calls = session_store.get_tool_calls(session_id, db_path=db_path)
    events = session_store.get_events(session_id, db_path=db_path)

    labels: list[str] = []
    eligible = judged = 0
    pairs = pair_rows_to_calls(rows, tool_calls)
    for i, (answer, call) in enumerate(pairs):
        spoken = spoken_turn_for_call(call, events)
        if not spoken:
            continue
        eligible += 1
        content_id = call.content_id if call else None
        narrative = _extraction_narrative(content_id, tool_calls)
        segments = build_citable_units(spoken)
        statements = _statements_so_far(pairs[: i + 1], content_id)
        try:
            verdict = await judge_spoken_turn(statements, narrative, segments)
            _check_alignment(verdict, segments)
        except Exception:
            logger.warning(
                "spoken-turn judge failed for session %s", session_id, exc_info=True
            )
            continue
        judged += 1
        _persist_verdict(session_id, statements, narrative, segments, verdict, db_path)
        labels.extend(s.label for s in verdict.sentences)

    if judged < eligible:
        logger.error(
            "spoken_faithful suppressed for session %s: judged %d of %d spoken "
            "turns, below the all-turns floor",
            session_id,
            judged,
            eligible,
        )
        return {}
    return aggregate_spoken(labels)
