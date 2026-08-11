"""Fixture turns -> the LiveKit `ChatContext` production sends the model.

Eval fixtures are authored in the Chat Completions message shape (system /
user / assistant-with-tool_calls / tool) because that is what reads well in
YAML. Production does not send that shape: it builds a `ChatContext` and lets
the LiveKit plugin render it for whichever API surface the backend uses.

This module does the same, so the request the harness sends is produced by
production's own converter (`ChatContext.to_provider_format`) rather than by a
parallel implementation living in the eval package. The previous approach —
a hand-written Chat-Completions-to-Responses converter here — diverged twice
without anyone noticing: it dropped the system message (passing the prompt as
the top-level `instructions` parameter) where production keeps it as a system
ITEM, and it ordered `function_call` items before the assistant's content
where production emits the message first. Role authority is load-bearing here
(a card-ablation eval found a system-role block structurally out-ranks a
tool-role source), so the placement of the prompt is not cosmetic.

Rendering for any surface — Responses or Chat Completions — is then the
plugin's job, which is what keeps eval honest when production's surface
changes.
"""

from typing import Any, Literal, cast

from livekit.agents.llm import ChatContext, FunctionCall, FunctionCallOutput


def build_chat_ctx(messages: list[dict[str, Any]]) -> ChatContext:
    """Build the `ChatContext` production would hold for these fixture turns.

    Assistant turns may carry `tool_calls`; `tool` turns are matched back to
    them by `tool_call_id`. Ordering within the context is left to the caller's
    message order — the plugin's converter decides the emitted item order.
    """
    ctx = ChatContext.empty()
    for m in messages:
        role = m.get("role")
        content = m.get("content")

        if role == "tool":
            ctx.insert(
                FunctionCallOutput(
                    call_id=m.get("tool_call_id", ""),
                    output=content or "",
                    is_error=bool(m.get("is_error", False)),
                )
            )
            continue

        msg = None
        if content:
            msg = ctx.add_message(
                role=cast(Literal["developer", "system", "user", "assistant"], role),
                content=content,
            )

        # Calls from one assistant turn must share a group so the plugin emits
        # them as production does — message, then every call, then every output.
        # LiveKit groups by the assistant message's item id, falling back to the
        # calls' own `group_id` when the turn had no text.
        group_id = msg.id if msg is not None else f"grp_{len(ctx.items)}"
        for tc in m.get("tool_calls") or []:
            fn = tc["function"]
            ctx.insert(
                FunctionCall(
                    call_id=tc["id"],
                    name=fn["name"],
                    arguments=fn["arguments"],
                    group_id=group_id,
                )
            )
    return ctx
