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

    Why both surfaces still exist, rather than moving everything to Responses
    and deleting this file (~90 lines including its tests):

    - The Ollama fallbacks (`gemma4:31b`, `gemma4:31b-cloud`) speak the
      OpenAI-compatible Chat Completions shim and have no Responses endpoint,
      so that code path stays regardless of what the OpenAI backends do. Only
      this quirk would go, not the branch.
    - The sub-agent has not moved because nothing measures whether reasoning
      improves extraction. Structured output is verified working on both
      surfaces (`TopicCard` and `Followups` both parse through
      `with_structured_output` on Responses + effort `low`), and the
      sub-agent's gate (`answer_faithfulness`) is green as it stands — so
      switching it would be a change on no evidence. One before/after run of
      that gate is what unblocks the move.
    - The eval runners keep their Chat Completions path deliberately: it is
      how a non-reasoning model gets measured against a reasoning one. That
      comparison produced the evidence for this migration (36 tool-routing
      cases: effort `none` 21/36, `low` 25/36), so deleting it would remove
      the ability to re-run the decision.
    """
    return {"reasoning_effort": "none"} if model.startswith(_GPT5_PREFIX) else {}
