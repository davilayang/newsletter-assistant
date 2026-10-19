# core/prompts/assembly.py
# Pure-function message-assembly orchestrator.
#
# Single source of truth for what a LiveKit ChatContext contains at any
# point in a session. Production paths (services/agent/...) load data +
# call these functions + write side-effects. Replay paths
# (packages/eval/src/eval/session_replays/...) load data from sessions.db +
# corpus.db and call the same functions. Neither side reimplements
# the orchestration.
#
# Per-turn cards (`compose_per_turn_messages`) are eval-only experimental
# inputs; production sends none. `compose_policy_injection`
# is replay-only since v0.30.0 — production no longer injects policy at
# the live LLM call; replay rebuilds it from `policy_log` for A/B
# comparison. Canonical replay order: Topic → Profile → Policy.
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


def compose_per_turn_messages(
    *,
    topic_card: dict[str, str | list[str]],
    profile_card: dict[str, str],
) -> list[Message]:
    """Per-turn Topic + Profile Card system messages, for eval arms only.

    Order: Topic → Profile. Either slot drops out when its card is empty.

    Does NOT include Policy — Policy is composed by `compose_policy_injection`
    (replay-only since v0.30.0).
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
    return out


def compose_policy_injection(policy: ResponsePolicy) -> Message:
    """Replay-only: compose one Policy system-message from a recorded ResponsePolicy.

    Production stopped injecting policy at the live LLM call in
    v0.30.0 (intent classifier + agent-side policy injection deleted);
    `policy_log` rows from earlier sessions remain replayable here.
    Calls `composers.compose_policy_message` via module attribute lookup
    at runtime so notebook-level monkey-patches propagate here without
    needing to patch both modules.
    """
    return {"role": "system", "content": composers.compose_policy_message(policy)}


def compose_per_turn_block_canonical(
    *,
    topic_card: dict[str, str | list[str]],
    profile_card: dict[str, str],
    policy: ResponsePolicy,
) -> list[Message]:
    """Replay-only union of `compose_per_turn_messages` + `compose_policy_injection`.

    Canonical replay order: Topic → Profile → Policy.

    Production does NOT produce this exact list — the lens layer (deleted
    in v0.31.0) and the policy layer (deleted in v0.30.0) are both
    gone live. This function rebuilds the historical order for replay
    notebooks that score recorded `policy_log` rows against alternative
    prompt / policy variants.
    """
    out = compose_per_turn_messages(
        topic_card=topic_card,
        profile_card=profile_card,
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
