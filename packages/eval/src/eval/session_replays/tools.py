# eval/session_replays/tools.py
#
# Tool-binding helpers for `run_ab(..., tools=[...])`. Promoted from the
# "Out (defer until a real consumer needs it)" list in README §"Scope
# deliberately kept narrow" — the consumer that crossed the bar was
# Notion bug `380d130d-6131-81d0-…f98` (Summary Exhaustivity Bias), where
# both failure modes A (confabulated denial) and B (save_note insertion
# under source attribution) needed tool-selection signal that the
# original prose-only contract didn't carry.
#
# Stub shape per README scope discipline: `(name, canned_result)` tuples
# — name + literal string returned when the tool fires. Callable-shape
# stubs (`(name, lambda args: ...)`) are still deferred until a consumer
# needs args-aware responses (mode A / B don't).
#
# The substrate doesn't drive tool selection itself — that lives in the
# notebook's `invoke` adapter, which must surface the SDK's tool-call
# events as a `TurnResponse(text, tool_calls)`. The runner threads the
# stub list through so the adapter can resolve each fired tool name to
# its canned result and feed it back into the next turn's history. The
# `recorded_tool_result` helper reads the production session's recorded
# tool output from `sub_agent_lookup`, so the canned result can match
# what the live agent actually saw on the same turn.

from .session import SessionReplay
from .sub_agent_lookup import get_core_llm_call

# A stub maps a tool name to a canned result string returned to the
# model when that tool fires during replay. Used by notebook adapters
# that wire their SDK's tool-call surface back into the cumulative
# history; the substrate itself doesn't execute tools.
ToolStub = tuple[str, str]


def recorded_tool_result(
    replay: SessionReplay,
    caller_name: str,
    *,
    turn_index: int = 0,
) -> str:
    """Resolve a canned result string from the replayed session's actual
    tool output, by reading `sessions.db.core_llm_calls`.

    The `caller_name` matches the existing `core.llm.call(..., caller_name=)`
    convention (e.g. `ask_about_content`, `extract_content`,
    `extract_topic_card`). `turn_index` selects which firing within the
    session — 0 picks the first call, 1 the second.

    Returns the recorded output string. Raises `CoreLLMCallNotFound`
    (from `sub_agent_lookup`) on a modern session where the row is
    missing — surfaces sink-write loss instead of silently swapping in
    an empty string. Returns an empty string for pre-`V032_DEPLOY_TS`
    sessions that have no backfilled row for the caller.

    The intended use is `tools=[(name, recorded_tool_result(replay, name))]`
    so replay's canned response on a tool fire matches what the model
    saw in production.
    """
    found = get_core_llm_call(
        replay.session_id,
        caller_name=caller_name,
        turn_index=turn_index,
        db_path=replay.sessions_db_path,
        strict_modern=False,
    )
    if found is None:
        return ""
    row, _source = found
    return row.output or ""
