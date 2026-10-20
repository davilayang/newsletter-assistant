# ---
# jupyter:
#   jupytext:
#     formats: ipynb,py:percent
#     text_representation:
#       extension: .py
#       format_name: percent
#       format_version: '1.3'
#       jupytext_version: 1.19.3
#   kernelspec:
#     display_name: Python 3 (ipykernel)
#     language: python
#     name: python3
# ---

# %% [markdown] tags=["header"]
# # Exact-replay single-turn dump
#
# Sibling of `dump__turn.ipynb`. Same goal (rebuild what the main agent
# saw at one specific turn) but **different fidelity strategy**: walk
# `sessions.db.turns` row-by-row in `id` order, including `tool_call` rows,
# and render each row as a proper OpenAI message — instead of joining
# consecutive assistant rows and filtering tool calls out.
#
# Walk-order message list at the chosen turn, including the tool roundtrip.
# Per-turn cards are eval-only; for production's exact context use
# `SessionReplay.production_messages`.
#
# ## Known fidelity gaps (audited 2026-05-29)
#
# **`sessions.db.turns` does NOT persist `tool` (role) result rows.**
# Across the whole DB: 2594 assistant + 670 tool_call + 2506 user + **0 tool**.
# Production tool returns live in Langfuse child observations and in derived
# tables (`corpus.contents`, `corpus.topic_attrs`) but never as a `turns`
# row. This notebook reconstructs each tool result from `corpus.contents.content_md`
# + `topic_attrs` — close to but not byte-equal what the main agent saw.
#
# **Lossy elements vs production:**
#
# - Tool result = `corpus` snapshot today, not the literal sub-agent extracted markdown
#   emitted at session time.
# - Intent classifier sub-call (input + output) not persisted locally — Langfuse only.
#   Output label is in `policy_log.intent`, used here.
# - Sub-agent extraction LLM call (input prompt + raw input) not persisted locally —
#   output reachable via `corpus`.
# - Topic Card snapshot drift if `topic_attrs` re-extracted since session time.
#
# **Faithful elements:**
#
# - Row ordering preserved (turn-level interleave between user / assistant / tool_call).
# - Per-turn Topic + Profile + Policy slots at a consistent point in the walk
#   (eval-only).
# - Session-rejoin block (`build_chat_context` summaries + timestamp).
# - prompt_body at index 0 = OpenAI cache anchor.
#
# Pairs with task #15 (persist sub-call LLM events locally) — when that lands,
# the reconstruction step becomes a lookup.

# %% tags=["config", "parameters"]
# Configuration — edit and re-run all cells.
SESSION_ID: str = "newsletter-16483caad3f8"
TURN_INDEX: int = 3  # 0-based user-turn ordinal — same semantics as dump__turn.ipynb.

MODEL: str = "gpt-4.1-mini"
TEMPERATURE: float = 0.0
MAX_TOKENS: int = 1024

SESSIONS_DB = "/Users/cyyang/GitHub/newsletter-assistant/data/sessions.db"
CORPUS_DB = "/Users/cyyang/GitHub/newsletter-assistant/data/corpus.db"

# %% tags=["imports"]
# Imports + workspace path setup.
import html as _html
import json
import os
import re
import sqlite3
import sys

from pathlib import Path

ROOT = Path.cwd().resolve()
while ROOT != ROOT.parent:
    py = ROOT / "pyproject.toml"
    if py.exists() and "[tool.uv.workspace]" in py.read_text():
        break
    ROOT = ROOT.parent
else:
    raise RuntimeError("workspace root (with [tool.uv.workspace]) not found above cwd")

for pkg in ("core", "knowledge", "eval"):
    src = ROOT / "packages" / pkg / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))

from core.prompts import get_prompt
from core.prompts.assembly import compose_per_turn_block_canonical
from eval.session_replays import SessionReplay
from IPython.display import HTML, Markdown, display
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI

assert Path(SESSIONS_DB).exists(), f"sessions.db not found at {SESSIONS_DB}"
assert Path(CORPUS_DB).exists(), f"corpus.db not found at {CORPUS_DB}"
assert os.environ.get(
    "OPENAI_API_KEY"
), "OPENAI_API_KEY not set — `uv run poe jupyter` loads .env"


# %% tags=["load"]
# Load session + per-turn data via the existing SessionReplay loader.
replay = SessionReplay(
    SESSION_ID,
    sessions_db_path=Path(SESSIONS_DB),
    corpus_db_path=Path(CORPUS_DB),
)
meta = replay.metadata()
prompt_label = meta.main_agent_prompt_label or "v2"
prompt_body = get_prompt("main_agent", prompt_label)
session_context = replay.session_context()

# `ReplayTurn` records give us reconstructed Topic / Profile / Policy per user turn.
# Use them as a lookup keyed by 0-based user ordinal.
replay_turns_by_ord = {t.ordinal: t for t in replay.turns()}
if TURN_INDEX not in replay_turns_by_ord:
    raise RuntimeError(
        f"TURN_INDEX={TURN_INDEX} out of range — session has "
        f"{len(replay_turns_by_ord)} user turn(s)"
    )
target_replay_turn = replay_turns_by_ord[TURN_INDEX]

display(
    Markdown(
        f"**Session:** `{meta.session_id}` (started `{meta.started_at[:19]}`)  \n"
        f"**Prompt label (live):** `{prompt_label}`  \n"
        f"**Target user turn (ord {TURN_INDEX}):** "
        f"`{target_replay_turn.user_text[:120]}`  \n"
        f"**Intent / Policy:** `{target_replay_turn.intent or '-'}` / "
        f"anchor=`{(target_replay_turn.policy.hook_anchor or '')[:60]}`"
    )
)

# %% [markdown]
# ## Walk `sessions.db.turns` and build the exact message list
#
# Pulls every row for this session in `id ASC` order via
# `SessionReplay.turns_with_tool_results()` (reconstructed from `events` +
# `tool_calls`). Each row becomes one (or two —
# for tool_call rows the paired role='tool' row provides the literal tool
# return) message.
#
# **Mapping:**
#
# | sessions.db role | Output message(s) |
# |---|---|
# | `user` | `{role: user}` then Topic Card (if any) + Profile Card + Policy (system messages — eval-only; production sends none) |
# | `assistant` | `{role: assistant, content: ...}` |
# | `tool_call` | `{role: assistant, content: "", tool_calls: [{id=tool_call_id, function: {name, arguments}}]}` followed immediately by `{role: tool, tool_call_id, content: <paired role='tool' row>}` |
# | `tool` | skipped during iteration — already emitted alongside its `tool_call` |
#
# For sessions persisted before `session_store._MIGRATE_TURNS_V2`, the
# paired `tool` row is absent; the walk falls back to `corpus.db`
# reconstruction and surfaces a warning. Post-migration sessions read the
# literal tool return directly.
#
# Walk stops AFTER the target user turn's injections — its post-generation
# assistant row is the prediction target, omitted from the prompt.

# %% tags=["adapter"]
_TOOL_CALL_RE = re.compile(r"^(?P<name>\w+)\((?P<args>.*)\)\s*$", re.DOTALL)


def _reconstruct_tool_result(content_id: str | None, corpus_path: str) -> str:
    """Legacy-session fallback: rebuild a tool return from `corpus.db`.

    Used only for sessions persisted BEFORE _MIGRATE_TURNS_V2 (no role='tool'
    rows in `sessions.db.turns`). Post-migration sessions read the literal
    tool return straight from the paired `tool` row via `tool_call_id`.

    Pulls `contents.content_md` + `topic_attrs` for the active content_id.
    """
    if not content_id:
        return "(tool result not reconstructable — no content_id)"
    with sqlite3.connect(corpus_path) as con:
        con.row_factory = sqlite3.Row
        c_row = con.execute(
            "SELECT title, author, url, content_md FROM contents WHERE content_id = ?",
            (content_id,),
        ).fetchone()
        attrs = con.execute(
            "SELECT attribute, value FROM topic_attrs "
            "WHERE content_id = ? AND valid_to IS NULL",
            (content_id,),
        ).fetchall()
    parts = []
    if c_row:
        parts.append(f"# {c_row['title'] or '(no title)'}")
        if c_row["author"]:
            parts.append(f"_by {c_row['author']}_")
        if c_row["url"]:
            parts.append(f"<{c_row['url']}>")
        if c_row["content_md"]:
            parts.append("\n## Cleaned content\n")
            parts.append(c_row["content_md"])
    if attrs:
        parts.append("\n## Topic Card (reconstructed from `topic_attrs`)\n")
        for a in attrs:
            parts.append(f"- **{a['attribute']}**: {a['value']}")
    if not parts:
        return (
            f"(tool result not reconstructable — no rows for content_id={content_id})"
        )
    parts.insert(
        0,
        "_Reconstructed from `corpus.db` snapshot — original tool return not "
        "persisted in `sessions.db.turns`._\n",
    )
    return "\n".join(parts)


rows = replay.turns_with_tool_results()
# Post-_MIGRATE_TURNS_V2 sessions carry role='tool' rows paired by tool_call_id.
# Build a lookup so the tool_call branch can resolve content without corpus.
tool_rows_by_call_id = {
    r["tool_call_id"]: r for r in rows if r["role"] == "tool" and r["tool_call_id"]
}
messages: list[dict] = [
    {"role": "system", "content": prompt_body},
]
if session_context.summaries_message:
    messages.append({"role": "assistant", "content": session_context.summaries_message})
messages.append({"role": "assistant", "content": session_context.timestamp_message})

user_seen = 0
walk_warnings: list[str] = []
for row in rows:
    rid, role, content = row["id"], row["role"], row["content"] or ""
    if role == "user":
        if user_seen > TURN_INDEX:
            break
        messages.append({"role": "user", "content": content})
        # Inject per-turn stack via the shared assembly orchestrator —
        # same code path production hits, so any composer drift surfaces
        # here automatically.
        rt = replay_turns_by_ord.get(user_seen)
        if rt is not None:
            messages.extend(
                compose_per_turn_block_canonical(
                    topic_card=rt.topic_card,
                    profile_card=rt.profile_card,
                    policy=rt.policy,
                )
            )
        else:
            walk_warnings.append(
                f"row {rid}: no ReplayTurn for ord {user_seen}, skipping per-turn "
                "injection"
            )
        if user_seen == TURN_INDEX:
            break  # Stop right before any post-target assistant row.
        user_seen += 1
    elif role == "assistant":
        messages.append({"role": "assistant", "content": content})
    elif role == "tool_call":
        m = _TOOL_CALL_RE.match(content)
        if not m:
            walk_warnings.append(
                f"row {rid}: tool_call content does not match 'name(args)' shape, "
                "treating as plain assistant message"
            )
            messages.append({"role": "assistant", "content": content})
            continue
        tool_name = m.group("name")
        tool_args = m.group("args")
        try:
            json.loads(
                tool_args
            )  # validate JSON; pass through as string per OpenAI spec.
        except json.JSONDecodeError:
            walk_warnings.append(
                f"row {rid}: tool_call args are not valid JSON, passing through as-is"
            )
        # Prefer the persisted tool_call_id (post-_MIGRATE_TURNS_V2). Fall back
        # to a synthesised id for legacy rows so OpenAI's tool-call pairing
        # still validates locally.
        call_id = row["tool_call_id"] or f"call_{rid}"
        messages.append(
            {
                "role": "assistant",
                # OpenAI requires a string here, empty when there's only a tool_call.
                "content": "",
                "tool_calls": [
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {"name": tool_name, "arguments": tool_args},
                    }
                ],
            }
        )
        paired = (
            tool_rows_by_call_id.get(row["tool_call_id"])
            if row["tool_call_id"]
            else None
        )
        if paired is not None:
            tool_content = paired["content"]
        else:
            # Legacy session pre-_MIGRATE_TURNS_V2: fall back to corpus
            # reconstruction using the same content-id heuristic as before.
            active_rt = replay_turns_by_ord.get(max(user_seen - 1, 0))
            next_rt = replay_turns_by_ord.get(user_seen)
            cid = (active_rt and active_rt.topic_content_id) or (
                next_rt and next_rt.topic_content_id
            )
            tool_content = _reconstruct_tool_result(cid, CORPUS_DB)
            walk_warnings.append(
                f"row {rid}: no paired role='tool' row (legacy session) — "
                f"falling back to corpus reconstruction for tool_call_id={call_id!r}"
            )
        messages.append(
            {
                "role": "tool",
                "tool_call_id": call_id,
                "content": tool_content,
            }
        )
    elif role == "tool":
        # Already emitted above when its paired tool_call row was processed.
        continue
    else:
        walk_warnings.append(f"row {rid}: unhandled role {role!r}, skipped")

print(
    f"Built {len(messages)} message(s). User turns walked: "
    f"{user_seen if user_seen <= TURN_INDEX else TURN_INDEX + 1}."
)
if walk_warnings:
    print("Warnings:")
    for w in walk_warnings:
        print(f"  - {w}")


# %% [markdown]
# ## Full message list — no truncation
#
# Same rendering shape as `dump__turn.ipynb` but with tool_call and tool
# messages shown distinctly. The reconstructed tool results carry the
# "_Reconstructed from `corpus.db`_" prefix so you can spot them at
# a glance.

# %% tags=["render"]
_ROLE_BG = {
    "system": "#eef1f5",
    "user": "#e8f4ea",
    "assistant": "#f6efe6",
    "tool": "#fffbe6",
}


def _summarise(msg: dict) -> str:
    if msg["role"] == "assistant" and msg.get("tool_calls"):
        tc = msg["tool_calls"][0]
        return f"{tc['function']['name']}({tc['function']['arguments'][:60]}…)"
    body = msg.get("content", "") or ""
    return body[:80].replace("\n", " ")


def _body(msg: dict) -> str:
    if msg["role"] == "assistant" and msg.get("tool_calls"):
        tc = msg["tool_calls"][0]
        return (
            f"<assistant tool_call>\nid: {tc['id']}\nname: {tc['function']['name']}\n"
            f"arguments: {tc['function']['arguments']}"
        )
    return msg.get("content", "") or ""


def _render(msgs):
    out = []
    for i, m in enumerate(msgs):
        bg = _ROLE_BG.get(m["role"], "#fafafa")
        body = _body(m)
        label = m["role"]
        if m["role"] == "assistant" and m.get("tool_calls"):
            label = "assistant (tool_call)"
        elif m["role"] == "tool":
            label = f"tool (tool_call_id={m.get('tool_call_id', '?')})"
        head = _summarise(m)
        out.append(
            '<details style="margin:0.25em 0; border:1px solid #ccc; '
            f'border-radius:4px; background:{bg};">'
            f'<summary style="padding:0.5em; cursor:pointer;"><b>[{i}] {label}</b> · '
            f"{len(body)} chars · {_html.escape(head)}…</summary>"
            '<pre style="white-space:pre-wrap; word-break:break-word; '
            'font-size:0.85em; padding:0.5em; margin:0;">'
            f"{_html.escape(body)}</pre></details>"
        )
    return "".join(out)


display(HTML(_render(messages)))

# %%
# Validate runner.build_messages against the notebook's exact-replay walk.
#
# build_messages does NOT reconstruct tool turns (sessions.db.turns has no
# tool-role rows pre-#16), so a byte-equal comparison only holds if we
# compare the SESSION-PREFIX slice and the FINAL per-turn block.
from eval.session_replays.runner import build_messages as runner_build_messages

target_turns = replay.turns(limit=TURN_INDEX + 1)
runner_messages = runner_build_messages(
    prompt_body,
    target_turns,
    TURN_INDEX,
    session_context=session_context,
)

print(f"runner.build_messages built {len(runner_messages)} message(s)")
print(f"notebook walk built       {len(messages)} message(s)")
print()

# 1. Session prefix (prompt + summaries + timestamp) must match exactly.
prefix_len = 3 if session_context.summaries_message else 2
print(f"--- Session prefix ({prefix_len} messages) byte-equal? ---")
prefix_match = runner_messages[:prefix_len] == messages[:prefix_len]
print(f"  {'✅' if prefix_match else '❌'} prefix slice match: {prefix_match}")
if not prefix_match:
    for i in range(prefix_len):
        r, n = runner_messages[i], messages[i]
        same = r == n
        print(
            f"  [{i}] {'✅' if same else '❌'} role={r.get('role')}/{n.get('role')} "
            f"content_head={(r.get('content') or '')[:60]!r}"
        )

# 2. Final per-turn block: user_text + Topic + Profile + Policy for TURN_INDEX.
print("\n--- Final user turn + per-turn block ---")
print(f"  runner last 4: {[m['role'] for m in runner_messages[-4:]]}")
print(
    "  notebook last n (skipping tool roundtrips): "
    f"{[m['role'] for m in messages[-6:]]}"
)

# 3. The user_text + composed Topic/Profile/Policy contents must match.
runner_tail = runner_messages[-4:]  # user + Topic + Profile + Policy
notebook_user_idx = next(
    i
    for i in range(len(messages) - 1, -1, -1)
    if messages[i]["role"] == "user"
    and messages[i]["content"] == target_replay_turn.user_text
)
notebook_tail = messages[notebook_user_idx : notebook_user_idx + 4]
tail_match = runner_tail == notebook_tail
print(
    f"\n  {'✅' if tail_match else '❌'} user+Topic+Profile+Policy byte-equal: "
    f"{tail_match}"
)
if not tail_match:
    for i, (r, n) in enumerate(zip(runner_tail, notebook_tail)):
        same = r == n
        print(
            f"  [{i}] {'✅' if same else '❌'} role={r.get('role')} "
            f"content_head={(r.get('content') or '')[:80]!r}"
        )


# %% [markdown]
# ## Send to endpoint
#
# No tool bindings — the recorded tool roundtrip is already in history
# as completed action. The candidate should generate the next assistant
# message based on that history without re-calling tools.
#
# Same `prompt_cache_key` strategy as `dump__turn.ipynb` for OpenAI prefix caching.

# %% tags=["fire"]
_CACHE_KEY = f"replay_exact::{SESSION_ID}::{prompt_label}"

_LLM = ChatOpenAI(
    model=MODEL,
    temperature=TEMPERATURE,
    max_completion_tokens=MAX_TOKENS,
    extra_body={"prompt_cache_key": _CACHE_KEY},
)


def _to_langchain(msg: dict):
    role = msg["role"]
    if role == "system":
        return SystemMessage(content=msg["content"])
    if role == "user":
        return HumanMessage(content=msg["content"])
    if role == "tool":
        return ToolMessage(content=msg["content"], tool_call_id=msg["tool_call_id"])
    if role == "assistant":
        tc = msg.get("tool_calls") or []
        if tc:
            # langchain expects `tool_calls=[{name, args, id}]` shape.
            lc_tc = [
                {
                    "name": c["function"]["name"],
                    "args": json.loads(c["function"]["arguments"])
                    if c["function"]["arguments"]
                    else {},
                    "id": c["id"],
                    "type": "tool_call",
                }
                for c in tc
            ]
            return AIMessage(content=msg.get("content", "") or "", tool_calls=lc_tc)
        return AIMessage(content=msg["content"])
    raise ValueError(f"unhandled role {role!r}")


async def invoke(msgs):
    try:
        result = await _LLM.ainvoke([_to_langchain(m) for m in msgs])
    except Exception as exc:
        return {"text": f"[ERROR: {exc!r}]", "usage": {}}
    text = result.content if isinstance(result.content, str) else str(result.content)
    tu = (result.response_metadata or {}).get("token_usage") or {}
    cached = ((tu.get("prompt_tokens_details") or {}).get("cached_tokens")) or 0
    prompt_t = tu.get("prompt_tokens") or 0
    completion_t = tu.get("completion_tokens") or 0
    return {
        "text": text,
        "usage": {
            "prompt_tokens": prompt_t,
            "cached_tokens": cached,
            "completion_tokens": completion_t,
            "hit_ratio": (cached / prompt_t) if prompt_t else 0.0,
        },
    }


_result = await invoke(messages)
replayed = _result["text"]
_u = _result["usage"]
print(f"Output length: {len(replayed)} chars")
print(
    f"Tokens — prompt={_u.get('prompt_tokens', 0)}, "
    f"cached={_u.get('cached_tokens', 0)}, "
    f"completion={_u.get('completion_tokens', 0)}, "
    f"hit_ratio={_u.get('hit_ratio', 0.0):.1%}"
)
print(f"Cache key: {_CACHE_KEY}")

# %% [markdown]
# ## Replayed vs recorded
#
# Same similarity metrics as `dump__turn.ipynb`. Reference response is
# the **first** `assistant` row in `sessions.db.turns` whose id is greater
# than the target user row — i.e. the literal next thing production said.
# Not the joined post-tool prose. For TURN_INDEX = 0 (fetch turn) this
# is the short preamble; for content-grounded turns it's the full answer.

# %% tags=["score"]
from difflib import SequenceMatcher


def _next_assistant_after_target_user(rows, target_user_ord):
    user_seen = 0
    in_target = False
    for row in rows:
        if row["role"] == "user":
            if user_seen == target_user_ord:
                in_target = True
                user_seen += 1
                continue
            user_seen += 1
        elif in_target and row["role"] == "assistant":
            return row["content"] or ""
    return ""


recorded = _next_assistant_after_target_user(rows, TURN_INDEX)
if not recorded:
    recorded = "(no assistant row after target user turn)"


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def _word_jaccard(a: str, b: str) -> float:
    aw, bw = set(a.lower().split()), set(b.lower().split())
    if not aw or not bw:
        return 0.0
    return len(aw & bw) / len(aw | bw)


ratio = _similarity(replayed, recorded)
jaccard = _word_jaccard(replayed, recorded)


from eval.session_replays import display_columns

display(
    Markdown(
        f"**SequenceMatcher ratio:** {ratio:.1%}  \n"
        f"**Word Jaccard:** {jaccard:.1%}  \n"
        f"_temperature={TEMPERATURE}; model={MODEL}. Reference = first assistant row "
        "after the target user turn._"
    )
)
display_columns(
    ("replayed (this notebook)", replayed),
    (f"recorded (live, prompt={prompt_label})", recorded),
    accents=["#fafafa", "#f5f1e8"],
)

# %% [markdown] tags=["act"]
# ## When this notebook is misleading
#
# - **Multi-emission turns.** Production at fetch turns emits TWO assistant rows
#   (pre-tool preamble + post-tool summary). This notebook predicts only the NEXT row
#   after the target user turn — for TURN_INDEX = 0 that's the short preamble. The juicy
#   post-tool prose is two rows further. Either set TURN_INDEX to a content-grounded
#   turn or extend the compare cell to walk multiple consecutive assistant rows.
# - **Tool result reconstruction (legacy sessions only).** For sessions persisted before
#   `_MIGRATE_TURNS_V2`, the `tool` content is rebuilt from `corpus.db` (cleaned
#   markdown + Topic Card), NOT the literal sub-agent extracted markdown the main agent
#   saw at session time. Differences: - The extraction prompt may have changed since the
#   session. This is now a bigger gap than a label bump: extraction moved to
#   knowledge-pipeline's service, which owns and versions its own prompts, and NA's
#   historical extraction prompts were deleted. - Topic Card may have been re-extracted
#   (`topic_attrs.valid_to IS NOT NULL` rows skipped). - The literal markdown structure
#   (Core idea / What's new / Likely follow-up questions / etc) is not reproduced — only
#   the cleaned content + Topic Card key/values. Post-migration sessions read the
#   original tool return verbatim from the `events`+`tool_calls` reconstruction; no
#   fallback warning fires.
# - **Intent classifier sub-call invisible.** The classifier ran a separate LLM call to
#   decide `policy_intent`. Only the LABEL is recorded (in `policy_log.intent`). The
#   classifier's prompt + raw response live in Langfuse only. The notebook injects the
#   resulting Policy directive but not the classification rationale.
# - **`tool_call_id` legacy fallback.** Post-migration rows carry the original
#   `FunctionCall.call_id`. Legacy rows (pre-`_MIGRATE_TURNS_V2`) didn't persist it; the
#   walk synthesises `call_{row_id}` so OpenAI's tool-call/tool-result pairing still
#   validates locally.
#
# Pairs with task #15 (persist sub-call LLM events locally so reconstruction becomes
# lookup) and #14 (assembly orchestrator).
