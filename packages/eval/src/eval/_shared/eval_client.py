"""Single builder for the eval-suite AsyncOpenAI client.

Construction only: each call site (`turn_decisions.helpers`, `turn_decisions.runner`,
`run_effects.llm_step`) keeps its own EVAL_MODEL/EVAL_API_KEY/EVAL_BASE_URL
env-var resolution, validation, and error messages — those diverge per site
(param overrides, OPENAI_API_KEY fallback, different error text) and are
left untouched. This helper only does the final `AsyncOpenAI(...)` call
every site already makes identically.
"""

from openai import AsyncOpenAI


def build_eval_client(
    *, api_key: str | None, base_url: str | None = None
) -> AsyncOpenAI:
    return AsyncOpenAI(api_key=api_key, base_url=base_url)
