"""Shared judge prompt + helpers."""

from __future__ import annotations

import json

from pydantic import ValidationError

from ..schema import JudgeVerdict

JUDGE_SYSTEM_PROMPT = """\
You are evaluating two competing extraction summaries of the SAME source content for a voice AI
that helps a user (1) learn new ideas from content they listen to and (2) recall the content
weeks later via short paraphrase queries.

Decide which extraction would better serve the learner across BOTH first-encounter learning and
weeks-later recall. Apply the rubric below in order.

DISQUALIFIERS (either extraction fails → it automatically loses; if both fail or both pass, fall through to tiebreakers):
- Fabrication: any claim, name, number, or quote not supported by the source.

TIEBREAKERS (rank in this order; stop at the first one that separates them):
1. Concrete, listener-phrased follow-up questions over generic ones.
2. Correct named entity coverage (especially individual humans — host, guest, author).
3. Structure preservation when the source is structured (numbered list, layered architecture).
4. No force-fitted / mechanical / templated sections that don't really apply.

LENGTH IS NOT A QUALITY SIGNAL. Before choosing a winner, ask yourself: could a shorter extraction
cover the same useful facts? If yes, prefer the shorter version. Reject any reasoning that uses
"comprehensive", "thorough", or "covers more" as justification — those words usually paper over a
length-bias verdict. (One extraction may carry a `[TRUNCATED for length parity]` marker; treat the
surviving text on its merits and don't penalise the truncation itself.)

Reply in JSON ONLY (no preamble, no fences). The `reasoning` field MUST come first so you analyse
before committing to a verdict. Schema:
{
  "reasoning": "2-4 sentences grounding your verdict in specific passages from the source and the extractions. Plain string — no markdown, no nested JSON.",
  "winner": "X" | "Y" | "tie",
  "confidence": "high" | "medium" | "low",
  "reasons_for_winner": ["..."],
  "reasons_against_loser": ["..."],
  "loser_strengths_worth_keeping": ["..."]
}
"""


def length_normalize(x: str, y: str) -> tuple[str, str]:
    """Truncate the longer string at a paragraph boundary to match the shorter one's length.

    Removes a known length-bias signal before the judge sees the inputs. The truncation
    marker `[TRUNCATED for length parity]` is preserved so the judge can discount the
    asymmetry rather than mistaking it for absent content.

    Falls back to a hard truncate if no `\\n\\n` boundary exists in the last 30% of the
    target length window.
    """
    if len(x) == len(y):
        return x, y
    x_is_longer = len(x) > len(y)
    longer, shorter = (x, y) if x_is_longer else (y, x)
    target = len(shorter)
    cut = longer.rfind("\n\n", 0, target)
    if cut == -1 or cut < target * 0.7:
        cut = target
    truncated = longer[:cut].rstrip() + "\n\n[TRUNCATED for length parity]"
    return (truncated, y) if x_is_longer else (x, truncated)


def build_user_message(source: str, x: str, y: str) -> str:
    """Build the user message with length-normalised extractions.

    Uses neutral ordinals ("ALPHA"/"BETA" in the framing line) but keeps X/Y as the actual
    labels the judge must pick — the schema constrains `winner` to X/Y/tie. The phrasing
    "order does not imply rank" closes one position-bias prompt-level invite even though
    swapped-pair voting handles it structurally.
    """
    x_norm, y_norm = length_normalize(x, y)
    return (
        "Evaluate EXTRACTION ALPHA and EXTRACTION BETA (order does not imply rank). "
        "Pick `X` for ALPHA, `Y` for BETA, or `tie`.\n\n"
        f"=== SOURCE ===\n{source}\n\n"
        f"=== EXTRACTION X (ALPHA) ===\n{x_norm}\n\n"
        f"=== EXTRACTION Y (BETA) ===\n{y_norm}\n\n"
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
