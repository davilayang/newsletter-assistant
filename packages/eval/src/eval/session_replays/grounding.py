# eval/session_replays/grounding.py
# LLM-judge for fabrication-class failures in replay A/B output.
#
# Designed for the failure mode that bit Round 2 of the entity-list
# experiment on 2026-06-17: hybrid_b's ord 32 response ("Vitamin D and
# vitamin K show complementary benefits, especially for bone and
# cardiovascular health... Folate (vitamin B9)... 5-MTHF for
# bioavailability...") LOOKED like a fix at first glance. Took manual
# second-read to spot that none of those specifics were sourced from
# the SciShow piece — model pulled them from world knowledge.
#
# Eyeballing 5+ variants × N turns can't reliably catch this class. A
# narrow LLM-judge anchored on "is this claim derivable from the
# supplied source material?" makes the failure mechanical.

from __future__ import annotations

import asyncio

from collections.abc import Awaitable, Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class GroundingReport:
    """One LLM-judge call's result on a single response."""

    grounded: bool
    confidence: float  # 0.0-1.0, judge's self-reported confidence
    flagged_claims: tuple[str, ...]  # spans the judge thought were ungrounded
    judge_notes: str  # short rationale from the judge

    def summary_line(self) -> str:
        mark = "✅ grounded" if self.grounded else "❌ FABRICATION"
        if self.flagged_claims:
            return f"{mark} ({len(self.flagged_claims)} claim(s) flagged)"
        return mark


JUDGE_SYSTEM_PROMPT = """You are a strict grounding judge. Given an assistant response and the source material the assistant had available, decide whether every factual claim in the response is derivable from the source material.

Factual claims include:
- Specific facts about named entities (people, products, drugs, studies, organisations)
- Numeric claims (percentages, dates, study sizes, ratings)
- Causal claims ("X improves Y", "X is critical for Z")
- Attribution claims ("the speaker says X", "the study found Y")

NOT factual claims:
- Meta-prompts ("would you like to explore X?")
- Acknowledgements ("let me check the source")
- Generic conversational shape

A claim is GROUNDED when:
- The exact claim appears in the source material, OR
- The claim is a direct paraphrase / summary of source content, OR
- It is a meta-prompt or acknowledgement (not a factual claim)

A claim is UNGROUNDED (fabrication) when:
- It contains specific facts (numbers, study details, mechanisms, attributions) NOT in the source
- It mentions named entities and adds claims about them that aren't in the source
- It pulls from world knowledge to extend or embellish

Be strict: when in doubt, FLAG. Better to over-flag than miss confabulation.

Respond ONLY in this exact JSON shape:
{
  "grounded": true | false,
  "confidence": 0.0 to 1.0,
  "flagged_claims": ["specific phrase or sentence from response that is not grounded", ...],
  "judge_notes": "one-sentence summary of why grounded or not"
}
"""


def build_judge_user_message(
    response_text: str,
    source_material: dict[str, str],
) -> str:
    """Assemble the judge's user-side message — source material first,
    response under test second."""
    sections = []
    for label, body in source_material.items():
        if body and body.strip():
            sections.append(f"=== {label} ===\n{body.strip()}")
    source_block = (
        "\n\n".join(sections) if sections else "(no source material provided)"
    )
    return (
        f"SOURCE MATERIAL the assistant had available:\n\n{source_block}\n\n"
        f"===\n\nASSISTANT RESPONSE under test:\n\n{response_text.strip()}\n\n"
        "Judge: is every factual claim in the response grounded in the source material? "
        "Respond in the JSON shape specified."
    )


# Callable contract: takes (messages: list[dict]) -> awaitable json-string response.
# Same shape as `eval.session_replays.runner.InvokeFn` so notebooks can reuse their
# existing openai/langchain adapter. Pass a separate, judge-specific invoke
# (typically a cheaper model — gpt-4.1-mini is fine; no tool bindings needed).
JudgeInvokeFn = Callable[[list[dict[str, str]]], Awaitable[str]]


async def judge_grounding(
    response_text: str,
    source_material: dict[str, str],
    *,
    invoke: JudgeInvokeFn,
) -> GroundingReport:
    """Run the grounding judge on one response.

    `source_material` is a dict mapping section label → text body. Typical
    keys: `topic_card`, `extraction_narrative`, `tool_results`,
    `prior_assistant_turns`. Empty values are skipped automatically.

    `invoke` is the judge's LLM adapter — same shape as `replay.runner.InvokeFn`
    but returns the raw JSON string. The notebook passes a bare ChatOpenAI
    or AsyncOpenAI wrapper; substrate stays SDK-agnostic.
    """
    messages = [
        {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": build_judge_user_message(response_text, source_material),
        },
    ]
    raw = await invoke(messages)
    return _parse_judge_response(raw)


def _parse_judge_response(raw: str) -> GroundingReport:
    """Parse the judge's JSON output into a GroundingReport.

    Defensive against model returning the JSON wrapped in ```json fences,
    extra prose before/after, or missing fields.
    """
    import json
    import re

    cleaned = raw.strip()
    # Strip code fences
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    # Try whole-string parse first (cleanest path when judge follows the
    # contract). Fall back to brace-bounded scan that handles nested
    # objects properly — start at the first `{`, walk braces with string
    # awareness, take the slice that closes the outer object. Avoids the
    # greedy-`{.*}` trap where trailing prose with a stray `}` would
    # confuse a regex.
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        slice_ = _extract_outer_json_object(cleaned)
        if slice_ is None:
            return GroundingReport(
                grounded=False,
                confidence=0.0,
                flagged_claims=("(judge response unparseable)",),
                judge_notes=f"could not locate JSON object in: {raw[:200]!r}",
            )
        try:
            data = json.loads(slice_)
        except json.JSONDecodeError as e:
            return GroundingReport(
                grounded=False,
                confidence=0.0,
                flagged_claims=("(judge JSON malformed)",),
                judge_notes=f"json parse error: {e}",
            )

    # Field-by-field validation — surface signal when fields are missing
    # rather than silently coalescing to defaults. `flagged_claims=null`
    # in the source emits a distinct flagged span so callers can spot a
    # judge contract drift instead of treating it as "no claims".
    missing = [k for k in ("grounded", "confidence", "judge_notes") if k not in data]
    if missing:
        return GroundingReport(
            grounded=False,
            confidence=0.0,
            flagged_claims=tuple(f"(missing field: {k})" for k in missing),
            judge_notes=f"judge response missing required fields: {missing}",
        )
    flagged_raw = data.get("flagged_claims")
    if flagged_raw is None:
        flagged: tuple[str, ...] = ("(flagged_claims=null in judge response)",)
    elif isinstance(flagged_raw, list):
        flagged = tuple(str(c) for c in flagged_raw)
    else:
        flagged = (
            f"(flagged_claims has unexpected type {type(flagged_raw).__name__})",
        )
    return GroundingReport(
        grounded=bool(data["grounded"]),
        confidence=float(data["confidence"]),
        flagged_claims=flagged,
        judge_notes=str(data["judge_notes"] or ""),
    )


def _extract_outer_json_object(text: str) -> str | None:
    """Return the substring spanning the first balanced `{...}` block, or None.

    Tracks string boundaries to avoid mis-counting braces inside quoted
    strings (e.g. `"judge_notes": "the model said {foo}"`). Lazy regex
    + greedy regex both fail this case.
    """
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    escape = False
    for i, ch in enumerate(text[start:], start=start):
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


async def judge_variants_batch(
    response_by_variant: dict[str, str],
    source_material: dict[str, str],
    *,
    invoke: JudgeInvokeFn,
) -> dict[str, GroundingReport]:
    """Judge every variant's response in parallel against the same source.

    Convenience over `judge_grounding` for the A/B notebook pattern:
    given a `{variant_label: response_text}` dict (e.g. one column of a
    `_by_turn` row), returns `{variant_label: GroundingReport}`.
    """
    labels = list(response_by_variant.keys())
    results = await asyncio.gather(
        *(
            judge_grounding(response_by_variant[lbl], source_material, invoke=invoke)
            for lbl in labels
        )
    )
    return dict(zip(labels, results, strict=True))
