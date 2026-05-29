# eval/replay/runner.py
# Cumulative-context A/B runner. Replays each user turn with the full
# prior history (matches production's append-only ChatContext) and feeds
# the recorded assistant response back as history for every variant so
# all variants see the same context the live agent saw.
#
# Decoupled from any LLM SDK: callers pass an `invoke` callable
# (`list[Message] -> Awaitable[str]`). Notebooks adapt langchain /
# openai-sdk / anthropic-sdk in two lines; tests pass a fake.

import asyncio

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from core.prompts.composers import (
    compose_policy_message,
    compose_profile_card_message,
    compose_topic_card_message,
)

from .overrides import TurnOverride
from .session import ReplayTurn, SessionContext, SessionReplay

Message = dict[str, str]  # {"role": "system"|"user"|"assistant", "content": ...}
InvokeFn = Callable[[list[Message]], Awaitable[str]]


@dataclass(frozen=True)
class TurnResult:
    turn_id: str
    ordinal: int
    user_text: str
    intent: str | None
    responses: dict[str, str]  # variant label → generated text
    recorded_response: str


@dataclass(frozen=True)
class ReplayResult:
    session_id: str
    variants: list[str]
    turns: list[TurnResult]


def _per_turn_block(turn: ReplayTurn, *, include_recorded: bool) -> list[Message]:
    """Build the system-message stack for one turn, matching production order:

    1. user
    2. Topic Card (system, when topic_content_id set)
    3. Profile Card (system, point-in-time)
    4. Response Policy (system)
    5. recorded assistant response (only on completed prior turns)
    """
    block: list[Message] = [{"role": "user", "content": turn.user_text}]
    topic_msg = compose_topic_card_message(turn.topic_card)
    if topic_msg:
        block.append({"role": "system", "content": topic_msg})
    if turn.profile_card:
        block.append(
            {
                "role": "system",
                "content": compose_profile_card_message(turn.profile_card),
            }
        )
    block.append({"role": "system", "content": compose_policy_message(turn.policy)})
    if include_recorded:
        block.append(
            {
                "role": "assistant",
                "content": turn.recorded_response or "(no recorded response)",
            }
        )
    return block


def build_messages(
    prompt_body: str,
    turns: list[ReplayTurn],
    current_idx: int,
    *,
    session_context: SessionContext | None = None,
) -> list[Message]:
    """Assemble the cumulative message list for `turns[current_idx]`.

    Order matches production assembly (`services/agent/src/agent/memory/context.py`
    + `agent.py:user_turn_completed`):

      1. system: prompt_body
      2. assistant: recent prior-session summaries (if `session_context` passed
         and `summaries_message` is set)
      3. assistant: timestamp pinned at session start (if `session_context` passed)
      4. for each turn 0..current_idx: user, Topic Card, Profile Card, Policy
         (+ recorded assistant for completed prior turns).

    `session_context=None` preserves the legacy substrate behaviour (skip the
    session-rejoin block). Callers wanting production fidelity should pass
    `session_context=replay.session_context()`.
    """
    messages: list[Message] = [{"role": "system", "content": prompt_body}]
    if session_context is not None:
        if session_context.summaries_message:
            messages.append(
                {"role": "assistant", "content": session_context.summaries_message}
            )
        messages.append(
            {"role": "assistant", "content": session_context.timestamp_message}
        )
    for i, turn in enumerate(turns[: current_idx + 1]):
        messages.extend(_per_turn_block(turn, include_recorded=(i < current_idx)))
    return messages


async def run_ab(
    replay: SessionReplay,
    prompts: dict[str, str],
    *,
    invoke: InvokeFn,
    limit: int | None = None,
    overrides: tuple[TurnOverride, ...] = (),
    include_session_context: bool = True,
) -> ReplayResult:
    """Replay every user turn against each prompt variant in parallel.

    `prompts` maps variant label → system prompt body. Variants are
    fanned out concurrently per turn (`asyncio.gather`); turns themselves
    run sequentially so cumulative-history semantics stay intact.

    `overrides` are applied to the loaded turns in order before message
    assembly — use them to hypothesise policy / intent fixes without
    touching production code. See `eval.replay.overrides`.

    `include_session_context` (default True) loads recent prior-session
    summaries + session-start timestamp via `replay.session_context()` and
    prepends them to every variant's message list, matching production's
    `build_chat_context`. Set False to reproduce the legacy substrate
    behaviour (no session-rejoin block).
    """
    if not prompts:
        raise ValueError("run_ab requires at least one prompt variant")
    turns = replay.turns(limit=limit)
    for override in overrides:
        turns = override(turns)
    variants = list(prompts.keys())
    results: list[TurnResult] = []

    session_context = replay.session_context() if include_session_context else None
    for i, turn in enumerate(turns):
        message_lists = {
            label: build_messages(
                prompts[label], turns, i, session_context=session_context
            )
            for label in variants
        }
        responses = await asyncio.gather(
            *(invoke(message_lists[label]) for label in variants)
        )
        results.append(
            TurnResult(
                turn_id=turn.id,
                ordinal=turn.ordinal,
                user_text=turn.user_text,
                intent=turn.intent,
                responses=dict(zip(variants, responses, strict=True)),
                recorded_response=turn.recorded_response,
            )
        )

    return ReplayResult(
        session_id=replay.session_id,
        variants=variants,
        turns=results,
    )
