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
# # Single-turn prompt reconstruction + faithfulness check
#
# Loads a recorded session, rebuilds the **exact `list[Message]`** sent to
# the LLM endpoint at the chosen turn, fires it at the same model, and
# renders the output side-by-side with the recorded response.
#
# Sibling of `ab_prompt__session.ipynb` and `ab_policy__session.ipynb` —
# same substrate (`eval.replay`), narrower scope. One session, one turn,
# one variant. Use when you need to:
#
# - See literally what production sent for one specific turn (no
#   truncation, every system message intact).
# - Verify the replay substrate reproduces a recorded response within
#   the noise floor (faithfulness contract verification).
# - Iterate on a single problem turn fast — one round-trip, no full-session A/B.
#
# **Layout:**
#
# 1. **Pre-flight** — flags fetch-shaped or pre-Topic-Card turns where the candidate
#    cannot reproduce `recorded_response` no matter what (no tool bindings).
# 2. **Message dump** — every system / user / assistant message that goes to the
#    endpoint, uncut. Click any block to expand. Includes the production
#    session-rejoin block (recent prior-session summaries + timestamp pinned at
#    session start, mirroring `services/agent/src/agent/memory/context.py:build_chat_context`).
# 3. **Skipped rows** — `tool_call` / `tool` rows pulled from `sessions.db` so the
#    reviewer can see the production tool roundtrip that produced the prose
#    appearing in `recorded_response`. **NOT sent to the candidate** — context only.
# 4. **Invoke + cache stats** — fires the dump at the endpoint, surfaces OpenAI
#    prompt-cache `hit_ratio`.
# 5. **Compare** — replayed vs recorded, side-by-side + soft similarity metrics.
#
# **Reproducibility budget** (updated):
#
# - Model snapshot: ✗ — model may have moved since session recorded.
# - `temperature` stochasticity: ✗ — default to `0.0` here for max lexical match.
# - Tool calls: ✗ — `role='tool_call'` rows skipped at replay; substrate tests prose only.
# - Topic Card snapshot drift: rare; loaded fresh from `raw_store.db`.
# - Session-rejoin context: **✓ NOW INCLUDED** — see `SessionReplay.session_context()`.
# - Lens injection: ✗ — production has `MEMORY_LENS_ENABLED=false`; lens path emits nothing in current prod state. Substrate omits accordingly.
#
# Even at `temp=0` expect ~stylistic but not lexically identical output
# unless production also ran `temp=0`. Treat the similarity numbers as
# soft signal, not pass/fail.

# %% tags=["config", "parameters"]
# Configuration — edit and re-run all cells.
SESSION_ID: str = "newsletter-16483caad3f8"
TURN_INDEX: int = 3  # 0-based user-turn ordinal (skips assistant-only rows)

MODEL: str = "gpt-4.1-mini"
TEMPERATURE: float = 0.0
MAX_TOKENS: int = 1024

SESSIONS_DB = "/Users/cyyang/GitHub/newsletter-assistant/data/sessions.db"
RAW_STORE_DB = "/Users/cyyang/GitHub/newsletter-assistant/data/raw_store.db"

# %% tags=["imports"]
# Imports + workspace path setup.
import html as _html
import os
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
from eval.replay import SessionReplay
from eval.replay.runner import build_messages
from IPython.display import HTML, Markdown, display
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

assert Path(SESSIONS_DB).exists(), f"sessions.db not found at {SESSIONS_DB}"
assert Path(RAW_STORE_DB).exists(), f"raw_store.db not found at {RAW_STORE_DB}"
assert os.environ.get(
    "OPENAI_API_KEY"
), "OPENAI_API_KEY not set — `uv run poe jupyter` loads .env"

# %% tags=["load"]
# Load session, pick target turn, rebuild the exact message list the agent sent.
replay = SessionReplay(
    SESSION_ID,
    sessions_db_path=Path(SESSIONS_DB),
    raw_store_db_path=Path(RAW_STORE_DB),
)
meta = replay.metadata()
prompt_label = meta.main_agent_prompt_label or "v2"
prompt_body = get_prompt("main_agent", prompt_label)

# Session-rejoin context — production's build_chat_context block (recent prior
# summaries + timestamp pinned at session start). Faithfully injected as the
# first messages after prompt_body, matching `services/agent/src/agent/memory/context.py`.
session_context = replay.session_context()

turns = replay.turns(limit=TURN_INDEX + 1)
if TURN_INDEX >= len(turns):
    raise RuntimeError(
        f"TURN_INDEX={TURN_INDEX} out of range — session has {len(turns)} user turn(s)"
    )
target = turns[TURN_INDEX]
messages = build_messages(
    prompt_body, turns, TURN_INDEX, session_context=session_context
)

_summary_chunks = (
    len((session_context.summaries_message or "").splitlines()) - 1
    if session_context.summaries_message
    else 0
)
display(
    Markdown(
        f"**Session:** `{meta.session_id}` (started `{meta.started_at[:19]}`)  \n"
        f"**Prompt label (live):** `{prompt_label}`  \n"
        f"**Session-rejoin context:** {_summary_chunks} prior-session summary line(s) + 1 timestamp  \n"
        f"**Target turn:** `{target.id}` (ordinal {target.ordinal}) — intent: `{target.intent or '-'}`  \n"
        f"**User text:** {target.user_text}  \n"
        f"**Cumulative history:** {TURN_INDEX} prior user turn(s) folded into context  \n"
        f"**Assembled messages:** {len(messages)} "
        f"(1 prompt + session-rejoin block + per-turn injection stack)"
    )
)

# %% tags=["adapter"]
import re

# Pre-flight — warn before dumping if this turn is structurally unreplayable.
# Two failure modes the substrate can't compensate for:
#   1. No Topic Card on target → no content grounding; candidate is blind.
#   2. user_text is fetch-shaped → production made a tool call; replay can't.
# Both produce a recorded_response that the candidate fundamentally cannot
# reproduce, no matter how good the prompt is.
_FETCH_RE = re.compile(r"^\s*(fetch|pull|grab|open|read|get me)\b|https?://", re.I)
_issues: list[str] = []

if target.topic_content_id is None:
    _issues.append(
        "target turn has no <code>topic_content_id</code> — likely a fetch-shaped or "
        "pre-content turn. Candidate cannot reproduce <code>recorded_response</code> "
        "because the tool roundtrip that would produce Topic Card grounding is filtered "
        "per substrate contract."
    )

if _FETCH_RE.search(target.user_text):
    _issues.append(
        "<code>user_text</code> matches fetch shape (action verb or URL) — the candidate "
        "has no tool bindings, so any <code>fetch_*</code> call production made here is "
        "unreproducible."
    )

if _issues:
    display(
        HTML(
            '<div style="border:2px solid #c83030; padding:0.75em; background:#fff0f0; margin:0.5em 0;">'
            '<h4 style="margin-top:0;">⚠️ Pre-flight: this turn is a poor dump target</h4>'
            "<ul>" + "".join(f"<li>{s}</li>" for s in _issues) + "</ul>"
            "<p>Recommendation: pick a turn whose <code>topic_content_id</code> is set and "
            "whose <code>user_text</code> is a content-grounded question. Continuing will dump "
            "a faithful message stack, but expect low similarity vs <code>recorded_response</code> "
            "and a confused replay.</p>"
            "</div>"
        )
    )
else:
    display(
        Markdown(
            "✓ **Pre-flight passed** — target has Topic Card grounding "
            "(`topic_content_id` set) and is not fetch-shaped."
        )
    )

# %% [markdown]
# ## Full message list — no truncation
#
# Every message production sent to the endpoint at this turn, in order.
# Each block is collapsible; click to expand the full content. Header
# shows index, role, byte count, and the first 80 chars for scanning.

# %% tags=["render"]
_ROLE_BG = {"system": "#eef1f5", "user": "#e8f4ea", "assistant": "#f6efe6"}


def _render_messages(msgs):
    out = []
    for i, m in enumerate(msgs):
        bg = _ROLE_BG.get(m["role"], "#fafafa")
        head = m["content"][:80].replace("\n", " ")
        out.append(
            f'<details style="margin:0.25em 0; border:1px solid #ccc; border-radius:4px; background:{bg};">'
            f'<summary style="padding:0.5em; cursor:pointer;"><b>[{i}] {m["role"]}</b> · '
            f'{len(m["content"])} chars · {_html.escape(head)}…</summary>'
            f'<pre style="white-space:pre-wrap; word-break:break-word; font-size:0.85em; padding:0.5em; margin:0;">'
            f'{_html.escape(m["content"])}</pre></details>'
        )
    return "".join(out)


display(HTML(_render_messages(messages)))

# %% [markdown]
# ## Skipped per substrate contract — context not sent to candidate
#
# `role IN ('tool_call', 'tool')` rows live in `sessions.db.turns` for this
# session but are filtered out of the message stack (`session.py` loader +
# `replay/README.md` faithfulness contract — *"replay tests prose, not tool
# selection"*).
#
# They are the **production tool roundtrips** — `fetch_subscription_item`
# invocations, transcripts, sub-agent extraction returns — whose output
# becomes the prose appearing in the next `assistant` row's
# `recorded_response`. The candidate inherits that prose via history but
# never sees what produced it.
#
# This block exists to make the gap visible. The candidate's input remains
# exactly what the cell above shows.

# %%
import sqlite3


def _fetch_skipped_rows(session_id: str, db_path: str) -> list[dict]:
    """Pull every tool_call / tool row in this session, ordered by sessions.db row id."""
    with sqlite3.connect(db_path) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT id, role, content FROM turns "
            "WHERE session_id = ? AND role IN ('tool_call', 'tool') "
            "ORDER BY id ASC",
            (session_id,),
        ).fetchall()
    return [
        {"id": r["id"], "role": r["role"], "content": r["content"] or ""} for r in rows
    ]


def _render_skipped(rows):
    if not rows:
        return (
            "<p><em>No <code>tool_call</code> / <code>tool</code> rows in this session — "
            "nothing skipped.</em></p>"
        )
    parts = [
        '<div style="border:2px dashed #c8a800; padding:0.5em; margin:0.5em 0; background:#fffbe6;">'
    ]
    for r in rows:
        bg = "#fff3cd" if r["role"] == "tool_call" else "#fff8e1"
        head = r["content"][:80].replace("\n", " ")
        parts.append(
            f'<details style="margin:0.25em 0; border:1px solid #c8a800; border-radius:4px; background:{bg};">'
            f'<summary style="padding:0.5em; cursor:pointer;"><b>[id={r["id"]}] {r["role"]}</b> · '
            f'{len(r["content"])} chars · {_html.escape(head)}…</summary>'
            f'<pre style="white-space:pre-wrap; word-break:break-word; font-size:0.85em; padding:0.5em; margin:0;">'
            f'{_html.escape(r["content"])}</pre></details>'
        )
    parts.append("</div>")
    return "".join(parts)


skipped_rows = _fetch_skipped_rows(SESSION_ID, SESSIONS_DB)
n_tool_call = sum(1 for r in skipped_rows if r["role"] == "tool_call")
n_tool = sum(1 for r in skipped_rows if r["role"] == "tool")
print(
    f"Found {len(skipped_rows)} skipped row(s): {n_tool_call} tool_call, {n_tool} tool."
)
display(HTML(_render_skipped(skipped_rows)))

# %% [markdown]
# ## Send to endpoint
#
# Bare `ChatOpenAI` — no tool bindings, no streaming. Sends the
# reconstructed `list[Message]` once and captures the full response.
#
# ### Prompt caching
#
# OpenAI auto-caches prompt prefixes >1024 tokens — no opt-in flag.
# `build_messages` already places `prompt_body` (the longest stable
# chunk) at index 0, so re-running this cell or iterating across turns
# of the same session reuses the cached prefix. A stable cache shard
# key (`prompt_cache_key`) is passed via `extra_body` to nudge the
# router toward the same shard across calls.
#
# Cache hits are surfaced below:
# `prompt_tokens` / `cached_tokens` / **hit ratio**. First call cold;
# subsequent re-runs against the same prefix should report a non-zero
# `cached_tokens` (typically ≥ the length of `prompt_body` plus any
# shared history prefix).

# %% tags=["fire"]
# Stable cache shard key per (session, prompt_label). Identical string
# across re-runs keeps the OpenAI router pointing at the same shard for
# higher hit rate.
_CACHE_KEY = f"replay::{SESSION_ID}::{prompt_label}"

_LLM = ChatOpenAI(
    model=MODEL,
    temperature=TEMPERATURE,
    max_completion_tokens=MAX_TOKENS,
    extra_body={"prompt_cache_key": _CACHE_KEY},
)
_LC = {"system": SystemMessage, "user": HumanMessage, "assistant": AIMessage}


async def invoke(msgs):
    try:
        result = await _LLM.ainvoke(
            [_LC[m["role"]](content=m["content"]) for m in msgs]
        )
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
# Two soft similarity metrics + side-by-side render. Neither metric is
# a pass/fail gate — they exist to flag dramatic divergence (10% vs 70%
# is meaningful; 62% vs 68% is noise).
#
# - **SequenceMatcher ratio** — character-level longest-common-subsequence; sensitive to phrasing.
# - **Word Jaccard** — set overlap on lowercased tokens; phrasing-invariant.

# %% tags=["score"]
from difflib import SequenceMatcher


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def _word_jaccard(a: str, b: str) -> float:
    aw, bw = set(a.lower().split()), set(b.lower().split())
    if not aw or not bw:
        return 0.0
    return len(aw & bw) / len(aw | bw)


recorded = target.recorded_response or "(no recorded response)"
ratio = _similarity(replayed, recorded)
jaccard = _word_jaccard(replayed, recorded)


def _column(label, body, accent):
    return (
        f'<div style="flex:1; min-width:0; padding:0.5em; border:1px solid #ccc; '
        f'border-radius:4px; margin:0.25em; background:{accent};">'
        f'<h4 style="margin-top:0;">{_html.escape(label)}</h4>'
        f'<pre style="white-space:pre-wrap; word-break:break-word; font-size:0.85em;">'
        f"{_html.escape(body)}</pre></div>"
    )


display(
    Markdown(
        f"**SequenceMatcher ratio:** {ratio:.1%}  \n"
        f"**Word Jaccard:** {jaccard:.1%}  \n"
        f"_temperature={TEMPERATURE}; model={MODEL}. Lexical parity expected only when production also ran temp=0 on the same model snapshot._"
    )
)
display(
    HTML(
        f'<div style="display:flex; flex-wrap:wrap;">'
        f'{_column("replayed (this notebook)", replayed, "#fafafa")}'
        f'{_column(f"recorded (live, prompt={prompt_label})", recorded, "#f5f1e8")}'
        f"</div>"
    )
)

# %% [markdown] tags=["act"]
# ## Reusing this notebook
#
# - Change `TURN_INDEX` and re-run cells from `load` downward to inspect a different turn in the same session.
# - Toggle `TEMPERATURE` between `0.0` and the production value to feel the stochastic floor.
# - Edit `MODEL` to test snapshot drift — lexical similarity will drop sharply across model versions even at `temp=0`.
# - The message dump is the ground-truth artefact — copy any block out for a one-shot LLM call with a candidate prompt swap.
# - If pre-flight warns, expect low similarity. Either pick a content-grounded turn or accept that you're inspecting context, not testing prose.
#
# ### Pick a meaningful turn
#
# ```python
# import sqlite3
# with sqlite3.connect(SESSIONS_DB) as con:
#     con.row_factory = sqlite3.Row
#     for r in con.execute(
#         "SELECT turn_index, intent, opening_angle, hook_anchor, topic_content_id "
#         "FROM policy_log WHERE session_id = ? ORDER BY turn_index ASC",
#         (SESSION_ID,),
#     ):
#         print(r["turn_index"], r["intent"], r["opening_angle"], (r["hook_anchor"] or "")[:50])
# ```
#
# Each `policy_log.turn_index` aligns 1:1 with `SessionReplay.turns()` ordinals — pick the index whose policy looks suspicious **and** whose `topic_content_id` is set, then set `TURN_INDEX` to it.
#
# ### Faithfulness floor (single-session, single-turn)
#
# On a typical mid-session content-grounded turn, expect `SequenceMatcher ≈ 25–55%` and
# `Word Jaccard ≈ 35–60%` at `temp=0` against `temp>0`-recorded text.
# Outside that band means either (a) production drifted (model upgrade,
# Topic Card moved, prompt label changed) or (b) the substrate's
# reconstruction lost something — worth digging.
#
# Fetch-shaped or pre-content turns will sit far below this floor — by
# design. Pre-flight should have warned.

# %%
