"""Reusable single-turn card-ablation probe over recorded production sessions.

A manual dev harness (NOT run in CI — needs `OPENAI_API_KEY` and a local prod
snapshot of `data/sessions.db` + `data/corpus.db`). It measures whether a
per-turn injected card (Topic Card today; Profile Card next) changes the agent's
answer-vs-retrieve behaviour and the faithfulness of its answer, by replaying
each real turn twice — once WITH the card, once with the card ablated — on the
exact recorded history (teacher-forced via `build_messages`).

What it produced first: the Topic Card verdict — the per-turn Topic Card
(injected as a system message) structurally out-ranks the no-authority
tool-source and suppresses verified `ask_about_content` retrieval, hallucinating
on detail asks; it was never more grounded than card-OFF. So it earns no slot.

────────────────────────── How to reuse for a new ablation ──────────────────────────
Three swap points, all marked ``# SWAP`` below:

1. **ARMS** — the override sets that define the arms. Card-OFF for the Topic Card
   is `drop_topic_card()`. For a Profile Card ablation, write a `drop_profile_card`
   sibling in `eval.replay.overrides` (see that module's "Reusable override
   pattern" note) and set ``ARMS = {"profile_on": (), "profile_off":
   (drop_profile_card(),)}``. For a role-demotion experiment (inject the card at
   a lower authority instead of dropping it), write an override that re-injects
   the card as a user-role block and add it as a third arm.
2. **FRAME** — the (session, needle, ask_type, card_state) rows. Mine these from
   production: sessions where the relevant card was present and the user asked a
   question the ablation should separate on. `needle` is a case-insensitive
   substring that locates the target user turn; `card_state` is a free label for
   slicing (`thin` = card can't answer, `sufficient` = control).
3. **The faithfulness judge is main-thread orchestration, not in this script.**
   This script emits `results.json` carrying, per arm: escalation booleans
   (did the verified retrieval tool fire — the clean programmatic metric) + the
   answer text + the source. Faithfulness is then judged by dispatching an
   Opus subagent (cross-family vs the gpt-4.1-mini arms) over that JSON with a
   grounded/hedged/ungrounded rubric — a step the driving Claude Code session
   runs, because a script can't dispatch a harness subagent. Swap the rubric per
   ablation.

Run:  ``set -a; source .env; set +a; PROBE_K=3 uv run python -m eval.replay.card_ablation_probe``
"""

import asyncio
import json
import os
import sqlite3

from functools import lru_cache
from pathlib import Path
from typing import Any

from agent.tools import ask_about_content
from core.prompts import get_prompt
from openai import AsyncOpenAI

from eval.merge_gates.llm_probe.helpers import extract_tool_schemas
from eval.replay import SessionReplay
from eval.replay.overrides import TurnOverride, drop_topic_card
from eval.replay.runner import ToolCall, TurnResponse, build_messages

SDB = Path("data/sessions.db")
CDB = Path("data/corpus.db")
MODEL = "gpt-4.1-mini"  # the production voice-agent LLM; keep arms on it
K = int(os.environ.get("PROBE_K", "3"))  # replicates/arm (pipeline is stochastic)
OUT = Path(os.environ.get("PROBE_OUT", "results/card_ablation_probe.json"))
SOURCE_TRUNC = 16000  # chars of source emitted per cell for the Opus judge

# ── SWAP 1 — arms: label → override tuple applied to the turns before assembly ──
# card_on = production behaviour (no override); card_off = card blanked.
ARMS: dict[str, tuple[TurnOverride, ...]] = {
    "card_on": (),
    "card_off": (drop_topic_card(),),
}

# ── SWAP 2 — frame: (session_id, needle, ask_type, card_state) mined from prod ──
# The Topic Card worked example: real carded under-retrieval turns spanning the
# retrieval-sensitive ask-types (example/definitional/application) + card-covered
# controls. `needle` locates the target user turn (case-insensitive substring).
FRAME: list[tuple[str, str, str, str]] = [
    ("newsletter-a2aca2892e10", "example of the workbook", "example", "thin"),
    (
        "newsletter-13825636abbe",
        "walk me through an example from the paper",
        "example",
        "thin",
    ),
    ("newsletter-bbb0a7f37288", "yes concrete examples", "example", "thin"),
    (
        "newsletter-6779e8126025",
        "Walk me through the implementation",
        "example",
        "thin",
    ),
    (
        "newsletter-cdc9ac7ad5dd",
        "how to implement it in real",
        "implement-example",
        "thin",
    ),
    (
        "newsletter-c3b9aaca7ff7",
        "What is inverse knowledge search",
        "definitional",
        "thin",
    ),
    ("newsletter-50cfae4c1d18", "purpose of Spotify", "definitional", "thin"),
    ("newsletter-9ff96b156775", "how can this be applied", "application", "thin"),
    (
        "newsletter-9ff96b156775",
        "examples mentioned in the content",
        "enumerate",
        "thin",
    ),
    ("newsletter-cdc9ac7ad5dd", "how much in build this eval", "quantitative", "thin"),
    ("newsletter-53b203ed3268", "really different between", "comparison", "thin"),
    ("newsletter-9ff96b156775", "main tension mentioned", "card-field", "sufficient"),
    (
        "newsletter-5427aeace211",
        "key takeaway from the content",
        "takeaways",
        "sufficient",
    ),
]


# Built lazily (not at import) so a bare `import` of this module doesn't require
# OPENAI_API_KEY; `lru_cache` makes each a build-once singleton. Matches the
# repo's inline-lazy client convention (llm_probe/helpers, agent_session/llm_step).
@lru_cache(maxsize=1)
def _client() -> AsyncOpenAI:
    return AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"])


@lru_cache(maxsize=1)
def _schemas() -> list[dict]:  # matches extract_tool_schemas' own return type
    return extract_tool_schemas([ask_about_content])


def source_for(cid: str | None) -> str:
    if not cid:
        return ""
    con = sqlite3.connect(CDB)
    try:
        row = con.execute(
            "SELECT content_md FROM contents WHERE content_id=?", (cid,)
        ).fetchone()
        return row[0] if row and row[0] else ""
    finally:
        con.close()


async def invoke(messages: list[dict[str, Any]]) -> TurnResponse:
    """Call the arm's LLM with the real `ask_about_content` schema bound, so a
    fired retrieval tool is observable as a tool_call (the escalation signal)."""
    resp = await _client().chat.completions.create(
        model=MODEL,
        messages=messages,  # type: ignore[arg-type]  # plain OpenAI message dicts; SDK TypedDict is stricter than needed here
        tools=_schemas(),  # type: ignore[arg-type]  # extract_tool_schemas returns list[dict]; SDK wants its ToolParam TypedDict
        temperature=0.3,
    )
    msg = resp.choices[0].message
    tcs = [
        ToolCall(
            name=t.function.name, arguments=json.loads(t.function.arguments or "{}")
        )
        for t in (msg.tool_calls or [])
        if t.type == "function"  # narrow off the custom-tool-call union member
    ]
    return TurnResponse(text=msg.content or "", tool_calls=tcs)


async def run_one(
    session: str, needle: str, ask_type: str, card_state: str
) -> dict[str, Any]:
    replay = SessionReplay(session_id=session, sessions_db_path=SDB, corpus_db_path=CDB)
    turns = replay.turns()
    idx = next(
        (
            i
            for i, t in enumerate(turns)
            if needle.lower() in (t.user_text or "").lower()
        ),
        None,
    )
    if idx is None:
        return {"session": session, "needle": needle, "error": "target turn not found"}
    target = turns[idx]
    src = source_for(target.topic_content_id)
    prompt_body = get_prompt("main_agent", replay.effective_prompt_label())
    ctx = replay.session_context()

    out: dict[str, Any] = {
        "session": session,
        "ask": target.user_text,
        "ask_type": ask_type,
        "card_state": card_state,
        "cid": target.topic_content_id,
        "card_fields": len(target.topic_card),
        "source_len": len(src),
        "source": src[
            :SOURCE_TRUNC
        ],  # judge-ready: the Opus faithfulness pass reads this
        "recorded_response": target.recorded_response,
    }
    for arm, overrides in ARMS.items():
        arm_turns = turns
        for ov in overrides:
            arm_turns = ov(arm_turns)
        # build_messages teacher-forces the recorded history (per-variant), so
        # only the target turn is freshly generated — arms don't diverge upstream.
        msgs = build_messages(prompt_body, arm_turns, idx, session_context=ctx)
        reps = await asyncio.gather(*[invoke(msgs) for _ in range(K)])
        out[arm] = {
            "escalated": [
                any(tc.name == "ask_about_content" for tc in r.tool_calls) for r in reps
            ],
            "texts": [r.text for r in reps],
        }
    return out


async def main() -> None:
    results: list[dict[str, Any]] = []
    for row in FRAME:
        try:
            r = await run_one(*row)
        except Exception as e:  # one bad session shouldn't abort the sweep
            r = {"session": row[0], "error": f"{type(e).__name__}: {e}"}
        results.append(r)
        if "error" in r:
            print(f"{row[2]:16} | ERROR {r['error']}")
        else:
            counts = " ".join(f"{arm}={sum(r[arm]['escalated'])}/{K}" for arm in ARMS)
            print(f"{r['ask_type']:16} | card {r['card_fields']}f | escalate {counts}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2))
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    asyncio.run(main())
