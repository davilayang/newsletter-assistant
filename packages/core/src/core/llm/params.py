# src/core/llm/params.py
# Per-model API-parameter quirks, shared by every OpenAI-compatible call
# site (langchain chains, the LiveKit voice loop, the offline eval runners)
# so they can't drift apart on the same model id.

from typing import Any

_GPT5_PREFIX = "gpt-5"


def model_quirk_kwargs(model: str) -> dict[str, Any]:
    """Extra request kwargs a given model needs to accept our standard
    payload — empty for models with no quirk.

    GPT-5.x on `/v1/chat/completions` rejects two things we always send:
    `tools` (which every function-calling turn and every langchain
    `with_structured_output` call emits) and any non-default `temperature`.
    Verified live against `gpt-5.6-luna` — `temperature: 0` alone returns
    `Unsupported value: 'temperature' does not support 0 with this model.
    Only the default (1) value is supported.`, and `tools` with no effort
    set returns `Function tools with reasoning_effort are not supported for
    gpt-5.6-luna in /v1/chat/completions. To use function tools, use
    /v1/responses or set reasoning_effort to 'none'.` (the model defaults
    to `medium`, so omitting the param does not avoid it). Sending
    `reasoning_effort="none"` unblocks both.

    Cost: the model then runs without reasoning (`reasoning_tokens: 0`).
    Getting reasoning back means moving to `/v1/responses`, which the
    LiveKit OpenAI plugin does not implement.
    """
    return {"reasoning_effort": "none"} if model.startswith(_GPT5_PREFIX) else {}
