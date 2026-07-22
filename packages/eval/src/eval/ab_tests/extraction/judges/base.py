"""Shared judge prompt loader + helpers.

Judge prompts live as text files in `judges/system_prompts/<version>.txt`.
The runner picks a version (default `v1` = engine-v2-era rubric; `v2` = user-value
rubric per F15). Loading is cached so the file is read at most once per process.
"""

from __future__ import annotations

import json

from functools import lru_cache
from pathlib import Path

from pydantic import ValidationError

from ..prompts import strip_design_notes
from ..schema import JudgeVerdict

_SYSTEM_PROMPTS_DIR = Path(__file__).parent / "system_prompts"

DEFAULT_JUDGE_PROMPT_VERSION = "v1"
"""Default judge prompt version. `v1` is the engine-v2-era rubric shipped in 0.20.3
(disqualifier + 4 proxy tiebreakers). `v2` is the F15 user-value rubric — opt-in
via the runner until baseline runs show it's the better ruler.

Versioning note: file labels are sequential (v1 = oldest preserved, v2 = next), not
tied to release-engine versions. The pre-0.20.3 judge prompt is not preserved as a
file — it only exists in git history.
"""


@lru_cache(maxsize=None)
def get_judge_system_prompt(version: str = DEFAULT_JUDGE_PROMPT_VERSION) -> str:
    """Return the judge system prompt for a version, with design-note headers stripped.

    Cached — files read once per process.
    """
    path = _SYSTEM_PROMPTS_DIR / f"judge_{version}.md"
    if not path.exists():
        raise KeyError(f"unknown judge prompt version: {version!r} (no file at {path})")
    return strip_design_notes(path.read_text())


def _discover_versions() -> tuple[str, ...]:
    if not _SYSTEM_PROMPTS_DIR.is_dir():
        return ()
    return tuple(
        sorted(
            p.stem.removeprefix("judge_")
            for p in _SYSTEM_PROMPTS_DIR.glob("judge_*.md")
        )
    )


JUDGE_PROMPT_VERSIONS: tuple[str, ...] = _discover_versions()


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
