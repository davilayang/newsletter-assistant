# src/agent/_import_guard.py
# Keeps `transformers` (and the `torch` it drags in) out of the voice-agent
# worker processes.

import sys

from types import ModuleType
from typing import Any, Sequence


class _RefuseTransformers:
    """A `sys.meta_path` finder that makes `import transformers` fail.

    Returning `None` from `find_spec` means "no opinion, ask the next finder";
    raising `ImportError` is what makes the import fail outright.
    """

    def find_spec(
        self,
        name: str,
        path: Sequence[str] | None = None,
        target: ModuleType | None = None,
    ) -> Any:
        if name == "transformers":
            raise ImportError("transformers is deliberately hidden during this import")
        return None


def preimport_langchain_without_transformers() -> None:
    """Import langchain's chat-model base with `transformers` made unavailable.

    `langchain_core/language_models/base.py` runs an OPTIONAL module-scope
    `try: from transformers import GPT2TokenizerFast / except ImportError:
    _HAS_TRANSFORMERS = False`. It only feeds `_get_token_ids_default_method`,
    a GPT-2 fallback tokenizer nothing in this repo reaches: `ChatOpenAI`
    overrides token counting with tiktoken, and no code here calls
    `get_token_ids` / `get_num_tokens` on any model.

    That second half is the load-bearing one, and it is narrower than
    "OpenAI-only". The `judges:` block of `config/models.yaml` declares
    `merge_gates` / `grader_validation` / `session_scores` on Anthropic, and
    `core.verification` builds a `ChatAnthropic` inside this very process —
    `spawn_answer_verification` is called from `agent.memory.context`.
    `ChatAnthropic` overrides `get_num_tokens_from_messages` but NOT
    `get_token_ids` / `get_num_tokens`, so those still fall through to the
    GPT-2 fallback. Calling either on a non-OpenAI model from a worker
    process would now raise langchain's `ImportError: Could not import
    transformers python package` — loudly, and confusingly, since the package
    IS installed. Nothing calls them today. If something needs to, count
    tokens with the provider's own API instead of reviving this fallback.

    `transformers` is installed regardless (a hard dependency of
    livekit-plugins-turn-detector), so without this the optional import
    succeeds and eagerly loads `transformers` + `torch`: measured at 2.2s vs
    1.3s for `import agent.agent` on a warm-cache laptop, and roughly 3.5x
    that on the production VM. LiveKit forks each idle/job worker from a
    forkserver that does not preload this repo's entrypoint, so every worker
    re-pays that import inside `AgentServer(initialize_process_timeout=...)`.
    On 2026-08-25 the default 10s budget was blown and the idle pool
    respawn-looped for five minutes.

    Call this BEFORE the first import that reaches langchain. Once
    `langchain_core.language_models.base` is in `sys.modules` with
    `_HAS_TRANSFORMERS = False`, later langchain imports reuse it.

    The finder is removed before returning, so the turn detector's own lazy
    `from transformers import AutoTokenizer` (inside
    `_EUORunnerBase.initialize()`, which runs in LiveKit's separate
    inference-executor process) still works.
    """
    guard = _RefuseTransformers()
    sys.meta_path.insert(0, guard)
    try:
        import langchain_core.language_models.base  # noqa: F401
    finally:
        sys.meta_path.remove(guard)
