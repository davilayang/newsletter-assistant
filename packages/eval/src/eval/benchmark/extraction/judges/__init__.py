"""LLM-as-judge implementations for the extraction A/B harness.

Two judges from different model families are required per spec §5.2 mandatory
mitigations. Each judge module exposes `JUDGE_ID` and an async `judge_pairwise`
function with a uniform signature so the runner can invoke them via the same
loop.
"""

from .base import (
    DEFAULT_JUDGE_PROMPT_VERSION,
    JUDGE_PROMPT_VERSIONS,
    build_user_message,
    get_judge_system_prompt,
)
from .openai_judge import JUDGE_ID as OPENAI_JUDGE_ID
from .openai_judge import judge_pairwise as openai_judge_pairwise

__all__ = [
    "DEFAULT_JUDGE_PROMPT_VERSION",
    "JUDGE_PROMPT_VERSIONS",
    "OPENAI_JUDGE_ID",
    "build_user_message",
    "get_judge_system_prompt",
    "openai_judge_pairwise",
]

# Anthropic judge is imported lazily by the runner to avoid the import cost
# when the user only wants the openai judge for a smoke test.
