"""Batch lock-rate measurement across multiple v2-labelled sessions.

Aggregates the ab_anchor leg comparison across N sessions to settle the
v4-no-policy provisional decision (task #22). For each session: load
replay, run 4 legs (current / anchor_on / no_policy / v4-no-policy),
auto-derive LOCK_TERMS from the session's top recorded anchor, compute
lock-rate per leg. Print per-session + aggregate table.

Run from workspace root:
    uv run --extra notebooks python scripts/v4_multisession_retest.py
"""

from __future__ import annotations

import asyncio
import os
import re
import sys

from collections import Counter
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for pkg in ("core", "knowledge", "eval"):
    sys.path.insert(0, str(ROOT / "packages" / pkg / "src"))

from core.config import Settings
from core.prompts import composers, get_prompt
from core.prompts.composers import ResponsePolicy
from eval.replay import SessionReplay, run_ab
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

_settings = Settings()
os.environ.setdefault("OPENAI_API_KEY", _settings.openai_api_key or "")

SESSIONS = [
    "newsletter-16483caad3f8",  # 11 turns, mechanism + focus
    "pr-review-0e6da127",  # 7 turns, mechanism + applicability
    "pr-review-603ef53f",  # 5 turns, mechanism only
]
PROMPT_LABEL = "v2"
MODEL = "gpt-4.1-mini"
TEMPERATURE = 0.3
MAX_TOKENS = 1024

SESSIONS_DB = ROOT / "data" / "sessions.db"
RAW_STORE_DB = ROOT / "data" / "raw_store.db"

assert SESSIONS_DB.exists() and RAW_STORE_DB.exists()
assert os.environ.get("OPENAI_API_KEY"), "OPENAI_API_KEY not set"

_LLM = ChatOpenAI(
    model=MODEL, temperature=TEMPERATURE, max_completion_tokens=MAX_TOKENS
)
_LC = {"system": SystemMessage, "user": HumanMessage, "assistant": AIMessage}


async def invoke(messages):
    try:
        result = await _LLM.ainvoke(
            [_LC[m["role"]](content=m["content"]) for m in messages]
        )
    except Exception as exc:
        return f"[ERROR: {exc!r}]"
    return result.content if isinstance(result.content, str) else str(result.content)


PROD_COMPOSE = composers.compose_policy_message


def _compose_with_anchor(policy: ResponsePolicy) -> str:
    parts = [f"Opening: {policy.opening_angle}"]
    if policy.hook_anchor:
        parts.append(f"Anchor on: {policy.hook_anchor}")
    if policy.next_move_type == "drill_down" and policy.topic_content_id:
        parts.append(
            f'Next move: drill_down via ask_about_content(content_id="{policy.topic_content_id}")'
        )
    else:
        parts.append(f"Next move: {policy.next_move_type}")
    return ". ".join(parts) + "."


def _compose_empty(_policy: ResponsePolicy) -> str:
    return ""


LEGS = {
    "leg1_current": (PROD_COMPOSE, PROMPT_LABEL),
    "leg2_anchor_on": (_compose_with_anchor, PROMPT_LABEL),
    "leg3_no_policy": (_compose_empty, PROMPT_LABEL),
    "leg4_notion": (_compose_empty, "v4-no-policy"),
}


@contextmanager
def _patched_composer(fn):
    orig = composers.compose_policy_message
    composers.compose_policy_message = fn
    try:
        yield
    finally:
        composers.compose_policy_message = orig


_prompt_cache: dict[str, str] = {}


def _prompt_for(label: str) -> str:
    if label not in _prompt_cache:
        _prompt_cache[label] = get_prompt("main_agent", label)
    return _prompt_cache[label]


def lock_rate(strings, terms):
    if not terms:
        return None
    return sum(1 for s in strings if terms.search(s or "")) / max(1, len(strings))


async def run_session(session_id: str):
    print(f"\n=== {session_id} ===")
    replay = SessionReplay(
        session_id,
        sessions_db_path=SESSIONS_DB,
        raw_store_db_path=RAW_STORE_DB,
    )
    meta = replay.metadata()
    actual_label = replay.effective_prompt_label()
    loaded_turns = replay.turns()
    print(
        f"label={actual_label} (recorded={meta.main_agent_prompt_label}), "
        f"turns={len(loaded_turns)}"
    )

    anchors = [t.policy.hook_anchor for t in loaded_turns if t.policy.hook_anchor]
    if not anchors:
        print("  no anchors in policy_log — skipping (no lock-rate signal)")
        return None
    top_anchor, top_n = Counter(anchors).most_common(1)[0]
    print(f"top_anchor={top_anchor!r} ({top_n}/{len(loaded_turns)})")
    terms = re.compile(rf"\b{re.escape(top_anchor)}\b", re.I)

    results = {}
    for label, (fn, plabel) in LEGS.items():
        print(f"  running {label} (prompt={plabel})...")
        with _patched_composer(fn):
            results[label] = await run_ab(
                replay,
                {plabel: _prompt_for(plabel)},
                invoke=invoke,
            )

    rec = [t.recorded_response for t in results["leg1_current"].turns]
    rec_rate = lock_rate(rec, terms)
    row = {"session": session_id, "top_anchor": top_anchor, "recorded": rec_rate}
    for label, res in results.items():
        plabel = LEGS[label][1]
        responses = [t.responses[plabel] for t in res.turns]
        row[label] = lock_rate(responses, terms)
    return row


async def main():
    rows = []
    for sid in SESSIONS:
        row = await run_session(sid)
        if row:
            rows.append(row)

    print("\n\n=== AGGREGATE ===")
    header = f"{'session':<26} {'top_anchor':<20} {'recorded':>10} {'leg1':>8} {'leg2':>8} {'leg3':>8} {'leg4':>8}"
    print(header)
    print("-" * len(header))
    for r in rows:
        print(
            f"{r['session']:<26} {r['top_anchor'][:18]:<20} "
            f"{r['recorded']:>10.0%} "
            f"{r['leg1_current']:>8.0%} {r['leg2_anchor_on']:>8.0%} "
            f"{r['leg3_no_policy']:>8.0%} {r['leg4_notion']:>8.0%}"
        )

    print("\n=== mean across sessions ===")
    for leg in ("leg1_current", "leg2_anchor_on", "leg3_no_policy", "leg4_notion"):
        vals = [r[leg] for r in rows]
        print(f"  {leg:<18} {sum(vals)/len(vals):>6.1%}")


if __name__ == "__main__":
    asyncio.run(main())
