# eval/session_replays/runner.py
# Cumulative-context A/B runner. Replays each user turn with the full
# prior history (matches production's append-only ChatContext) and feeds
# the recorded assistant response back as history for every variant so
# all variants see the same context the live agent saw.
#
# Decoupled from any LLM SDK: callers pass an `invoke` callable
# (`list[Message] -> Awaitable[str | TurnResponse]`). Notebooks adapt
# langchain / openai-sdk / anthropic-sdk in two lines; tests pass a fake.
#
# Tool-binding mode: when `tools=[...]` is passed to `run_ab`, callers
# return a `TurnResponse(text, tool_calls)` and the runner threads the
# stub list through `TurnResult.responses` so downstream rendering /
# assertion can read fired tool selections and arguments. Stub-shape
# discipline lives in `tools.py` (`(name, canned_result_str)` only —
# callable stubs deferred per README scope guidance).

import asyncio

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from core.prompts.assembly import (
    assemble_full_context,
    compose_per_turn_block_canonical,
)

from .overrides import TurnOverride
from .session import ReplayTurn, SessionContext, SessionReplay
from .tools import ToolStub

Message = dict[str, str]  # {"role": "system"|"user"|"assistant", "content": ...}


@dataclass(frozen=True)
class ToolCall:
    """One tool invocation surfaced by the notebook adapter's `invoke` fn.

    `arguments` is the parsed dict the model emitted (notebooks parse the
    raw JSON / SDK-specific shape before constructing this). Empty dict
    when the model fires a no-arg tool.
    """

    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TurnResponse:
    """Structured response for tool-aware replays.

    Notebooks adapt their SDK's tool-call surface (OpenAI's
    `choice.message.tool_calls`, Anthropic's `content[*].type=='tool_use'`,
    LangChain's `AIMessage.tool_calls`) into this minimal shape before
    returning from `invoke`. Substrate stays SDK-agnostic.

    `text` is the user-visible prose for the turn — may be empty when the
    model produced only tool calls (no spoken / written response).
    """

    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)


# Notebooks may return either a plain string (prose-only legacy contract)
# or a `TurnResponse` (tool-aware). The runner branches on `tools=()` vs
# `tools=(...)` to decide which contract to honour.
InvokeFn = Callable[[list[Message]], Awaitable[str | TurnResponse]]


@dataclass(frozen=True)
class TurnResult:
    turn_id: str
    ordinal: int
    user_text: str
    intent: str | None
    # Variant label → generated response. When `run_ab` is called WITHOUT
    # `tools=[...]`, values are plain `str` (prose-only legacy contract);
    # when called WITH `tools=[...]`, values are `TurnResponse(text,
    # tool_calls)`. Branching at the runner edge keeps existing notebooks
    # working unchanged while letting tool-aware consumers opt in.
    responses: dict[str, str | TurnResponse]
    recorded_response: str


@dataclass(frozen=True)
class ReplayResult:
    session_id: str
    variants: list[str]
    turns: list[TurnResult]


def _per_turn_injection(turn: ReplayTurn) -> list[Message]:
    """Per-turn system-message stack (Topic → Profile → Policy) via assembly."""
    return compose_per_turn_block_canonical(
        topic_card=turn.topic_card,
        profile_card=turn.profile_card,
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

    Delegates ordering to `core.prompts.assembly.assemble_full_context`,
    which adds per-turn cards production does not send; use
    `SessionReplay.production_messages` for production's context. Adapts the existing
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
    tools: tuple[ToolStub, ...] | list[ToolStub] = (),
) -> ReplayResult:
    """Replay every user turn against each prompt variant in parallel.

    `prompts` maps variant label → system prompt body. Variants are
    fanned out concurrently per turn (`asyncio.gather`); turns themselves
    run sequentially so cumulative-history semantics stay intact.

    `overrides` are applied to the loaded turns in order before message
    assembly — use them to hypothesise policy / intent fixes without
    touching production code. See `eval.session_replays.overrides`.

    `include_session_context` (default True) loads recent prior-session
    summaries + session-start timestamp via `replay.session_context()` and
    prepends them to every variant's message list, matching production's
    `build_chat_context`. Set False to reproduce the legacy substrate
    behaviour (no session-rejoin block).

    `tools` (default `()`) is the tool-binding stub list — `(name,
    canned_result_str)` tuples promoted from the deferred-features list
    (README §"Scope deliberately kept narrow"). When empty, `invoke`
    returns `str` (prose-only legacy contract) and `TurnResult.responses`
    values are strings. When non-empty, `invoke` returns `TurnResponse`
    (text + tool_calls) and `TurnResult.responses` values are
    `TurnResponse` objects so downstream rendering / assertion can read
    fired tool selections. The substrate itself doesn't execute tools —
    the notebook's `invoke` adapter wires its SDK's tool-call surface
    into the `TurnResponse` shape and (where multi-step is needed)
    resolves each fired tool's canned result from `tools` before
    continuing the turn.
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
