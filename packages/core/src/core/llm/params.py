# src/core/llm/params.py
# Per-model API-parameter quirks, shared by every OpenAI-compatible call site
# so they can't drift apart on the same model id.

from typing import Any

_GPT5_PREFIX = "gpt-5"


def model_quirk_kwargs(model: str) -> dict[str, Any]:
    """Extra request kwargs a model needs on `/v1/chat/completions`.

    GPT-5.x rejects both a `tools` payload and any non-default `temperature`
    there unless `reasoning_effort="none"` rides along; it defaults to
    `medium`, so omitting the parameter does not avoid the 400.

    Still live: the sub-agent chain runs gpt-5.6-luna on Chat Completions, and
    `with_structured_output` sends tools. Backends that declare
    `reasoning_effort` in models.yaml use the Responses API instead and never
    reach this.
    """
    return {"reasoning_effort": "none"} if model.startswith(_GPT5_PREFIX) else {}
