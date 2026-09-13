# src/agent/_import_guard.py
# Keeps `transformers` out of worker processes.

import sys

from types import ModuleType
from typing import Any, Sequence


class _RefuseTransformers:
    def find_spec(
        self,
        name: str,
        path: Sequence[str] | None = None,
        target: ModuleType | None = None,
    ) -> Any:
        if name == "transformers":
            raise ImportError("transformers is deliberately hidden during this import")
        return None  # no opinion — ask the next finder


def preimport_langchain_without_transformers() -> None:
    """Import langchain's chat-model base with `transformers` made unavailable.

    `langchain_core/language_models/base.py` optionally imports
    `GPT2TokenizerFast` at module scope; because `transformers` is installed
    here (livekit-plugins-turn-detector depends on it) that import otherwise
    succeeds and costs `import agent.agent` about 0.4s and 31 MB of RSS —
    measured at 0.94s guarded vs 1.34s unguarded, three runs each. Every worker
    re-pays that inside `AgentServer(initialize_process_timeout=…)`, LiveKit's
    forkserver not preloading this repo's entrypoint.

    Safe only while nothing here calls `get_token_ids` / `get_num_tokens`,
    the sole users of that tokenizer. Not an OpenAI-only claim: this process
    also builds a `ChatAnthropic` (`core.verification`), which does not
    override them. Count tokens with the provider's API, never by reviving
    this fallback.

    Call before the first import that reaches langchain. The finder is
    removed on the way out, so the turn detector's own lazy
    `from transformers import AutoTokenizer` still works.
    """
    guard = _RefuseTransformers()
    sys.meta_path.insert(0, guard)
    try:
        import langchain_core.language_models.base  # noqa: F401
    finally:
        sys.meta_path.remove(guard)
