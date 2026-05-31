# core/prompts/assembly.py
# Pure-function message-assembly orchestrator.
#
# Single source of truth for what a LiveKit ChatContext contains at any
# point in a session. Production paths (services/agent/...) load data +
# call these functions + write side-effects. Replay paths
# (packages/eval/src/eval/replay/...) load data from sessions.db +
# raw_store.db and call the same functions. Neither side reimplements
# the orchestration.
#
# Two-function per-turn split matches production's actual append units —
# `inject_per_turn` (lens path) and `inject_response_policy_for_turn`
# (policy path) run concurrently via asyncio.gather in agent.py. Each
# production path corresponds to ONE function here. Replay walks both in
# a canonical ordering (Topic → Profile → lens → Policy); the canonical
# ordering is REPLAY's truth, not necessarily production's literal
# race-resolved order. See `assemble_full_context` docstring for the
# trade-off.
#
# Cache contract: messages appended in deterministic order so OpenAI's
# auto-prompt-prefix cache hits.

from dataclasses import dataclass
from datetime import datetime
from typing import TypedDict

# Patchability contract: composer callables must be called via
# `composers.<fn>(...)` (runtime module-attribute lookup), NEVER via
# `from .composers import compose_X` (import-time binding). Eval
# notebooks patch `composers.compose_policy_message` to A/B anchor /
# no-policy variants; an import-time binding would silently bypass the
# patch. `ResponsePolicy` is fine to import directly — it's a type, not
# a patch target.
from core.prompts import composers
from core.prompts.composers import (
    ResponsePolicy,
)


class Message(TypedDict):
    role: str  # "system" | "user" | "assistant"
    content: str


@dataclass(frozen=True)
class PriorSummary:
    started_at: datetime
    summary: str


def build_session_prefix(
    summaries: list[PriorSummary],
    timestamp_dt: datetime,
) -> list[Message]:
    """Build the assistant messages production injects at session start.

    Mirrors services/agent/src/agent/memory/context.py:build_chat_context.
    Returns 1–2 messages:
      - 1 message (timestamp only) if `summaries` is empty.
      - 2 messages (summaries + timestamp) otherwise.
    """
    out: list[Message] = []
    if summaries:
        lines = [
            f"[{s.started_at.strftime('%Y-%m-%d %H:%M')}] {s.summary}"
            for s in summaries
        ]
        out.append(
            {
                "role": "assistant",
                "content": "Previous conversation session summaries:\n"
                + "\n".join(lines),
            }
        )
    timestamp_str = timestamp_dt.strftime("%A, %B %d, %Y at %I:%M %p UTC")
    out.append(
        {"role": "assistant", "content": f"Current date and time: {timestamp_str}."}
    )
    return out


def compose_lens_path_messages(
    *,
    topic_card: dict[str, str | list[str]],
    profile_card: dict[str, str],
    lens_message: str | None,
) -> list[Message]:
    """Mirror what `inject_per_turn` (the lens path) appends to chat_ctx.

    Order: Topic → Profile → lens.

    `lens_message` semantics — codex finding #3:
      - `None` → no lens slot (caller has no lens, e.g. replay).
      - `""`   → empty-but-present lens; still skipped at emit time.
      - non-empty string → real lens content.
    Truthy gate excludes both None and "".

    Does NOT include Policy — Policy is composed by `compose_policy_injection`.
    """
    out: list[Message] = []
    topic_msg = composers.compose_topic_card_message(topic_card)
    if topic_msg:
        out.append({"role": "system", "content": topic_msg})
    if profile_card:
        out.append(
            {
                "role": "system",
                "content": composers.compose_profile_card_message(profile_card),
            }
        )
    if lens_message:
        out.append({"role": "system", "content": lens_message})
    return out


def compose_policy_injection(policy: ResponsePolicy) -> Message:
    """Mirror what `inject_response_policy_for_turn` appends — one Policy message.

    Calls `composers.compose_policy_message` via module attribute lookup at
    runtime (not a captured-at-import-time binding) so notebook-level
    monkey-patches on `composers.compose_policy_message` propagate here
    without needing to patch both modules. See
    `eval/notebooks/ab_anchor__session.ipynb` for the patching pattern.
    """
    return {"role": "system", "content": composers.compose_policy_message(policy)}


def compose_per_turn_block_canonical(
    *,
    topic_card: dict[str, str | list[str]],
    profile_card: dict[str, str],
    lens_message: str | None,
    policy: ResponsePolicy,
) -> list[Message]:
    """Union of `compose_lens_path_messages` + `compose_policy_injection`.

    Canonical replay order: Topic → Profile → lens → Policy.

    Production does NOT produce this exact list — its two paths run
    concurrently via asyncio.gather, so the race may interleave Policy
    differently. This function picks ONE deterministic ordering for replay
    so the snapshot test has a stable expected output. Replay's emitted
    order may differ from production's race-resolved order by one slot.
    """
    out = compose_lens_path_messages(
        topic_card=topic_card,
        profile_card=profile_card,
        lens_message=lens_message,
    )
    out.append(compose_policy_injection(policy))
    return out


def assemble_full_context(
    prompt_body: str,
    session_prefix: list[Message],
    history_turns: list[tuple[str, list[Message], str]],
    current_turn: tuple[str, list[Message]],
) -> list[Message]:
    """Assemble the cumulative `list[Message]` for the current generation step.

    Output order:
        [prompt_body] + session_prefix + flatten(history_turns) + current_turn
    where each history entry expands to:
        user, *per_turn_block, recorded_assistant
    and the current entry expands to:
        user, *per_turn_block
    (no assistant — that's what we ask the LLM to produce).
    """
    messages: list[Message] = [{"role": "system", "content": prompt_body}]
    messages.extend(session_prefix)
    for user_text, per_turn_block, recorded in history_turns:
        messages.append({"role": "user", "content": user_text})
        messages.extend(per_turn_block)
        messages.append({"role": "assistant", "content": recorded})
    user_text, per_turn_block = current_turn
    messages.append({"role": "user", "content": user_text})
    messages.extend(per_turn_block)
    return messages
