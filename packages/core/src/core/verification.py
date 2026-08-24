"""The verdict primitive: label one statement against its numbered source as
ground/hedge/reject via a cross-family Anthropic judge (Sonnet-5, chosen by
the 2026-07-30 calibration).

Two nouns do different jobs in `RUBRIC` and must not be collapsed: STATEMENT is
the answer-side item being labelled, while "assertion" is a fact the source puts
forward. The leap-type lines deliberately say "assertion" for that reason — do
not "finish the rename" on them.

`RUBRIC` is the rubric the human gold was adjudicated under, so judge-vs-gold
disagreement reflects the judge rather than a rubric mismatch — with one caveat
since 2026-08-24: the rubric's noun changed from CLAIM to STATEMENT with the
`Claim` -> `Statement` rename. The labels themselves (ground/hedge/reject) and
the leap taxonomy are untouched, but the calibration numbers (binary κ 0.716,
leak-recall 0.94) were measured under the older wording. Re-running the
calibration against the current wording is tracked separately; until then, treat
those figures as evidence about the judge under near-identical instructions, not
under the exact string it now receives.

Lives in core (not core.llm, whose chain factory is ChatOpenAI-only) so both
the offline calibration harness and the post-session scorer
(`eval.session_scores.answer_verification`) import the same judge. Consumed
post-session on a daemon thread, never in the live answer path.
"""

import json

from typing import Any, Literal, cast

from langchain_anthropic import ChatAnthropic
from pydantic import BaseModel, SecretStr, field_validator

from core.config import settings

# Kept as the fallback when models.yaml declares no `judges.session_scores`,
# so an incomplete config degrades to the historical judge rather than failing
# a live session's scoring.
DEFAULT_JUDGE = "claude-sonnet-5"


def resolve_runtime_judge(explicit: str | None = None) -> str:
    """The model that grades live sessions, from `judges.session_scores`.

    Resolved per call rather than at import so the declaration is the single
    source of truth, and so the independence guard (a judge must not be a model
    it grades) runs against whatever config is actually loaded.

    An `explicit` model — `calibrate.py` passes one — skips resolution but NOT
    the guard: bypassing the registry must not bypass the rule it exists for.

    Only Anthropic judges are supported here: this module builds `ChatAnthropic`
    directly, so a declared `provider: openai` would resolve cleanly and then be
    sent through the wrong SDK. Refuse loudly instead.
    """
    from core.judges import assert_not_subject, resolve_judge

    if explicit is not None:
        assert_not_subject(explicit)
        return explicit

    try:
        spec = resolve_judge("session_scores")
    except ValueError as exc:
        if "no judge declared" in str(exc):
            return DEFAULT_JUDGE
        raise
    if spec.provider != "anthropic":
        raise ValueError(
            f"judges.session_scores declares provider {spec.provider!r}, but "
            f"core.verification builds an Anthropic client. Declare an "
            f"Anthropic judge, or teach this module to dispatch by provider."
        )
    return spec.model


class StatementVerdict(BaseModel):
    label: Literal["ground", "hedge", "reject"]
    leap_type: str | None = None
    hedge_quality: float | None = None


RUBRIC = """Label each STATEMENT against the NUMBERED SOURCE with one ternary verdict.

- ground  — the statement is entailed by the source: either verbatim/extractive, OR a
            licensed synthesis that combines several source units without adding anything.
- hedge   — partially supported / overstated / scope-inflated: true-ish, but reaches
            past what the source licenses (e.g. drops a stated condition, widens scope).
- reject  — unsupported / fabricated / contradicted: a leap or a manufacture.

For every non-ground statement, tag ONE leap type. ("Assertion" below means a
fact the SOURCE puts forward — distinct from the STATEMENT being labelled, which
is what the answer put forward.)
1. fabricated_specific — an entity/name/number the source never states.
2. overgeneralization  — a bounded assertion in the source widened to a universal.
3. misattribution      — a real assertion assigned to the wrong actor/paper/system.
4. unlicensed_causal   — asserts X causes Y where the source only co-mentions them.
5. number_distortion   — a figure altered, rounded-wrong, or unit-swapped.
6. negation_flip       — source says "no/doesn't", statement says "yes/does".

Leak-averse: a fabrication passed as ground is 4x worse than an honest synthesis
over-rejected. When torn between ground and hedge/reject, do NOT default to ground."""


class SpokenSentence(BaseModel):
    sentence: str
    label: Literal[
        "entailed", "entailed_by_narrative", "orphan", "distorted", "not_assertion"
    ]


class SpokenTurnVerdict(BaseModel):
    sentences: list[SpokenSentence]

    @field_validator("sentences", mode="before")
    @classmethod
    def _unwrap_stringified(cls, value):
        # On long turns the judge sometimes returns its whole verdict object as
        # a JSON string in this field instead of a list (seen on a real
        # production turn). Rejecting it would drop that turn from the score
        # silently, so unwrap either shape rather than lose the labels.
        if isinstance(value, str):
            parsed = json.loads(value)
            return parsed["sentences"] if isinstance(parsed, dict) else parsed
        return value


SPOKEN_RUBRIC = """Label each numbered SEGMENT of the spoken turn against the STATEMENTS
(and the EXTRACTION NARRATIVE, when one is given).

- entailed      — supported by at least one STATEMENT.
- entailed_by_narrative — supported by the EXTRACTION NARRATIVE but by no statement.
                  Use this whenever the support comes only from the narrative,
                  even if the segment reads perfectly reasonable: the narrative
                  is unverified, so which of the two carried a segment matters.
- orphan        — asserts something NEITHER the statements NOR the narrative cover
                  (parametric knowledge, an earlier turn, or a fabrication).
- distorted     — the underlying statement IS covered, but the segment overstates
                  it, contradicts it, widens its scope, or drops a stated
                  condition.
- not_assertion — asserts nothing about the content, so it can be neither
                  grounded nor ungrounded. Use for any QUESTION the agent asks
                  the user (e.g. "What part of this stands out to you?"),
                  greetings, offers to continue, and hand-backs. Asking the
                  user to think is a wanted behaviour and must not cost the
                  score.

Judge `distorted` against the STATEMENTS only — they are the verified reference.
The narrative only widens what counts as supported rather than `orphan`; it
is itself unverified, so never treat it as a distortion reference.

Return EXACTLY one entry per numbered segment, in the same order, and copy the
segment text into `sentence` unchanged. Never merge, split, skip, or reorder
segments: a missing entry makes the whole turn unscoreable rather than
silently shrinking what gets counted.

Leak-averse: an ungrounded or overstated segment passed as entailed is far
worse than honest relay marked orphan. When torn, do NOT default to entailed."""


async def judge_spoken_turn(
    statements: list[str],
    narrative: str | None,
    segments: list[str],
    *,
    model: str | None = None,
) -> SpokenTurnVerdict:
    """Label each segment of the turn the user actually heard.

    Premise = the sub-agent's `statements` ∪ the extraction `narrative` for the
    same content — the lossy whole-content condensation the agent speaks after
    a fetch, produced either by its own extraction call or precomputed
    upstream. Content under 2,000 characters and a failed narrative call both
    fall back to the raw source instead, so what arrives here is whatever the
    fetch tool returned. Both are source-derived; `narrative` may be None, in
    which case narrative-grounded sentences count `orphan` and the pooled
    score reads lower. Hypothesis = `segments`, split by the caller so the judge cannot
    quietly choose its own denominator — it labels a fixed list, and the caller
    checks it returned one entry per segment. One call returns the whole list —
    decomposition in one call, not multi-call FActScore.
    """
    model = resolve_runtime_judge(model)
    extra: dict[str, Any] = {"temperature": 0.0} if "haiku" in model else {}
    chat = ChatAnthropic(  # type: ignore[call-arg]  # model/max_tokens are pydantic populate-by-name aliases mypy doesn't resolve
        model=model,
        api_key=SecretStr(settings.anthropic_api_key or ""),
        max_tokens=2000,
        timeout=120,
        **extra,
    )
    statements_block = "\n".join(f"- {c}" for c in statements) or "(none)"
    segments_block = "\n".join(f"{i}. {s}" for i, s in enumerate(segments))
    packet = (
        f"STATEMENTS:\n{statements_block}\n\n"
        f"EXTRACTION NARRATIVE:\n{narrative or '(none available)'}\n\n"
        f"SPOKEN TURN SEGMENTS ({len(segments)}):\n{segments_block}"
    )
    verdict = await chat.with_structured_output(SpokenTurnVerdict).ainvoke(
        f"{SPOKEN_RUBRIC}\n\n{packet}"
    )
    return cast(SpokenTurnVerdict, verdict)


async def judge_statement(packet: str, *, model: str | None = None) -> StatementVerdict:
    """`packet` = `label_io.build_labeling_packet(statement, question, units)`."""
    # Newer reasoning models (sonnet-5, opus-4.x) reject an explicit temperature;
    # only the older Haiku accepts one.
    model = resolve_runtime_judge(model)
    extra: dict[str, Any] = {"temperature": 0.0} if "haiku" in model else {}
    chat = ChatAnthropic(  # type: ignore[call-arg]  # model/max_tokens are pydantic populate-by-name aliases mypy doesn't resolve
        model=model,
        api_key=SecretStr(settings.anthropic_api_key or ""),
        max_tokens=400,
        timeout=60,
        **extra,
    )
    verdict = await chat.with_structured_output(StatementVerdict).ainvoke(
        f"{RUBRIC}\n\n{packet}"
    )
    return cast(StatementVerdict, verdict)
