"""Shared judge prompt + helpers."""

from __future__ import annotations

import json

from pydantic import ValidationError

from ..schema import JudgeVerdict

JUDGE_SYSTEM_PROMPT = """\
You are evaluating two competing extraction summaries of the SAME source content for a voice AI
that helps a user (1) learn new ideas from content they listen to and (2) recall the content
weeks later via short paraphrase queries.

The voice agent's runtime stack:
- Reads the extraction at fetch time and uses it for the opening summary + multi-turn follow-up dialogue.
- Has an `ask_about_content` tool that re-fetches the full source on demand for deep-dive questions
  not directly answered by the extraction.
- The cached extraction is stable: the same extraction is reused for recall weeks later.

Your task: read the SOURCE, then EXTRACTION X and EXTRACTION Y. Decide which would better serve
the learner across BOTH first-encounter learning and weeks-later recall.

Important fairness rules:
1. Length is NOT a quality signal. A leaner extraction with strong "Likely follow-up questions"
   that pre-empt the predictable drilldowns can be BETTER than a longer one that force-fits sections,
   because the runtime layer can always re-fetch via `ask_about_content` for off-menu questions.
2. Penalise force-fitted / mechanical / templated content that doesn't really apply.
3. Reward concrete, listener-phrased follow-up questions over generic ones.
4. Reward correct named entity coverage (especially individual humans — host/guest/author).
5. Reward structure preservation when the source is structured (numbered list, layered architecture).
6. Faithfulness to the source matters; flag fabrications.

Reply in JSON ONLY (no preamble, no fences) with this schema:
{
  "winner": "X" | "Y" | "tie",
  "confidence": "high" | "medium" | "low",
  "reasons_for_winner": ["..."],
  "reasons_against_loser": ["..."],
  "loser_strengths_worth_keeping": ["..."]
}
"""


def build_user_message(source: str, x: str, y: str) -> str:
    return (
        f"=== SOURCE ===\n{source}\n\n"
        f"=== EXTRACTION X ===\n{x}\n\n"
        f"=== EXTRACTION Y ===\n{y}\n\n"
        "Reply in JSON only."
    )


def parse_failure_verdict(judge_id: str, error: str) -> JudgeVerdict:
    """Construct a tie-verdict that records why the real verdict couldn't be parsed.

    A judge that fails to return parseable JSON (truncation, malformed output,
    SDK rate-limit) shouldn't kill the run — it should degrade to a tie that
    preserves audit trail in the reasons field. Aggregation already treats ties
    as position-bias evidence, which is the right semantic here too.
    """
    return JudgeVerdict(
        judge_id=judge_id,
        winner="tie",
        confidence="low",
        reasons_for_winner=[f"parse_error: {error}"],
        reasons_against_loser=[],
        loser_strengths_worth_keeping=[],
    )


def parse_judge_response(judge_id: str, raw: str) -> JudgeVerdict:
    """Parse a judge's raw text into a JudgeVerdict, degrading to tie on any error."""
    try:
        parsed = json.loads(raw)
        return JudgeVerdict(judge_id=judge_id, **parsed)
    except (json.JSONDecodeError, ValidationError, TypeError) as e:
        return parse_failure_verdict(judge_id, repr(e))
