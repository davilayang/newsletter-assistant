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
from .session import ReplayTurn, SessionReplay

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
    prompt_body: str, turns: list[ReplayTurn], current_idx: int
) -> list[Message]:
    """Assemble the cumulative message list for `turns[current_idx]`.

    History entries (turns < current_idx) include the recorded assistant
    response. The current turn omits it — that's what the LLM is asked
    to produce.
    """
    messages: list[Message] = [{"role": "system", "content": prompt_body}]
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
) -> ReplayResult:
    """Replay every user turn against each prompt variant in parallel.

    `prompts` maps variant label → system prompt body. Variants are
    fanned out concurrently per turn (`asyncio.gather`); turns themselves
    run sequentially so cumulative-history semantics stay intact.

    `overrides` are applied to the loaded turns in order before message
    assembly — use them to hypothesise policy / intent fixes without
    touching production code. See `eval.replay.overrides`.
    """
    if not prompts:
        raise ValueError("run_ab requires at least one prompt variant")
    turns = replay.turns(limit=limit)
    for override in overrides:
        turns = override(turns)
    variants = list(prompts.keys())
    results: list[TurnResult] = []

    for i, turn in enumerate(turns):
        message_lists = {
            label: build_messages(prompts[label], turns, i) for label in variants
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
