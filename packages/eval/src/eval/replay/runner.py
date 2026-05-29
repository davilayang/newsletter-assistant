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

from core.prompts.assembly import (
    assemble_full_context,
    compose_per_turn_block_canonical,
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


def _per_turn_injection(turn: ReplayTurn) -> list[Message]:
    """Per-turn system-message stack (Topic → Profile → lens → Policy) via assembly."""
    return compose_per_turn_block_canonical(
        topic_card=turn.topic_card,
        profile_card=turn.profile_card,
        lens_message=turn.lens_message,
        policy=turn.policy,
    )


def build_messages(
    prompt_body: str,
    turns: list[ReplayTurn],
    current_idx: int,
    *,
    session_context: SessionContext | None = None,
) -> list[Message]:
    """Assemble the cumulative message list for `turns[current_idx]`.

    Delegates ordering to `core.prompts.assembly.assemble_full_context` so
    replay and production share the same orchestrator. Adapts the existing
    `SessionContext` (used by notebook callers) into the assembly's
    list[Message] prefix shape.

    `session_context=None` preserves the legacy substrate behaviour (skip
    the session-rejoin block). Callers wanting production fidelity pass
    `session_context=replay.session_context()`.
    """
    prefix: list[Message] = []
    if session_context is not None:
        if session_context.summaries_message:
            prefix.append(
                {"role": "assistant", "content": session_context.summaries_message}
            )
        prefix.append(
            {"role": "assistant", "content": session_context.timestamp_message}
        )

    history_turns: list[tuple[str, list[Message], str]] = []
    for turn in turns[:current_idx]:
        history_turns.append(
            (
                turn.user_text,
                _per_turn_injection(turn),
                turn.recorded_response or "(no recorded response)",
            )
        )
    current = turns[current_idx]
    return assemble_full_context(
        prompt_body=prompt_body,
        session_prefix=prefix,
        history_turns=history_turns,
        current_turn=(current.user_text, _per_turn_injection(current)),
    )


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
