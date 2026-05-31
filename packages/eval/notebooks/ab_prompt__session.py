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
# # `main_agent` session A/B — production-fidelity prompt comparison
#
# Thin consumer of `eval.replay`. Loads a real production session,
# rebuilds each turn's Topic Card / Profile Card / Response Policy from
# `sessions.db` + `raw_store.db`, runs every variant against the cumulative
# history, and renders **three columns per turn**: prompt A, prompt B,
# and the recorded response the live agent produced at that moment.
#
# Composers come from `core.prompts.composers` — the same module the
# production agent imports — so this notebook cannot silently drift from
# prod.
#
# **Injection stack** (matches `services/agent/src/agent/memory/context.py:build_chat_context`
# + `inject_per_turn`), assembled in `eval.replay.build_messages`:
#
# 1. system: main_agent prompt body
# 2. assistant: recent prior-session summaries (up to 3)
# 3. assistant: timestamp pinned at session start
# 4. per turn: user → Topic Card (system) → Profile Card (system) → Response Policy (system) → assistant response (history turns only)
#
# `run_ab(..., include_session_context=True)` (default) loads steps 2–3
# via `replay.session_context()`. Pass `include_session_context=False`
# to reproduce the legacy substrate (turns 4 only).
#
# **Out of scope** (known fidelity gaps — eyeball at your own risk):
#
# - **Tool bindings.** The workbench LLM is a bare `ChatOpenAI(...)`; production binds the full agent tool set via LiveKit. Prompt changes whose primary effect is on *which tool the model picks* cannot be tested here.
# - **Tool calls during replay.** `role='tool_call'` rows in `sessions.db.turns` are skipped — the workbench tests prompt prose, not tool selection.
# - **Lens injection.** `MEMORY_LENS_ENABLED=false` in production already; lens path emits nothing in current prod state; correctly omitted here.
# - **Session intent.** Aspirational per ADR-014 — no code path injects it yet.
# - **Injection ordering non-determinism.** Production fires Profile + Policy concurrently via `asyncio.gather`; relative order can vary. The substrate picks a canonical ordering (Topic → Profile → Policy) for within-session reproducibility.

# %% tags=["config", "parameters"]
# Configuration — edit and re-run all cells.
SESSION_ID: str = "newsletter-3d6074d653fb"
PROMPT_A: str = "v3"
PROMPT_B: str = "v1"
MODEL: str = "gpt-4.1-mini"
TEMPERATURE: float = 0.3
MAX_TOKENS: int = 1024
TURN_LIMIT: int = 20
SHOW_RECORDED: bool = True

SESSIONS_DB = "/Users/cyyang/GitHub/newsletter-assistant/data/sessions.db"
RAW_STORE_DB = "/Users/cyyang/GitHub/newsletter-assistant/data/raw_store.db"

# %% tags=["imports"]
# Imports + workspace path setup.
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
from eval.replay import SessionReplay, run_ab
from IPython.display import HTML, Markdown, display
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

assert Path(SESSIONS_DB).exists(), f"sessions.db not found at {SESSIONS_DB}"
assert Path(RAW_STORE_DB).exists(), f"raw_store.db not found at {RAW_STORE_DB}"
assert os.environ.get(
    "OPENAI_API_KEY"
), "OPENAI_API_KEY not set — `uv run poe jupyter` loads .env"

# %% tags=["load"]
# Load session + prompts. Fails loud if labels missing.
replay = SessionReplay(
    SESSION_ID,
    sessions_db_path=Path(SESSIONS_DB),
    raw_store_db_path=Path(RAW_STORE_DB),
)
meta = replay.metadata()

PROMPT_DIR = ROOT / "packages" / "core" / "src" / "core" / "prompts" / "main_agent"
prompts: dict[str, str] = {}
for label in (PROMPT_A, PROMPT_B):
    if not (PROMPT_DIR / f"{label}.md").exists():
        raise RuntimeError(f"prompt {label!r} not found in {PROMPT_DIR}")
    prompts[label] = get_prompt("main_agent", label)

display(
    Markdown(
        f"**Session:** `{meta.session_id}` (started `{meta.started_at}`)  \n"
        f"**Recorded with prompt:** `{meta.main_agent_prompt_label or '(unknown)'}`  \n"
        f"**A vs B:** `{PROMPT_A}` vs `{PROMPT_B}`  \n"
        f"**Model:** `{MODEL}` (temp={TEMPERATURE}, max_tokens={MAX_TOKENS})  \n"
        f"**Summary:** {(meta.summary or '')[:240]}…"
    )
)

# %% tags=["adapter"]
# LLM adapter — turn the substrate's role/content dicts into langchain
# messages for `ChatOpenAI.ainvoke`. Two lines is the price of keeping the
# runner SDK-agnostic.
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


# %%

# %% [markdown]
# ## Run the A/B
#
# `len(turns) × 2` API calls. Variants are parallelised within each turn;
# turns themselves run sequentially so cumulative history stays intact.

# %% tags=["fire"]
# %%time
result = await run_ab(replay, prompts, invoke=invoke, limit=TURN_LIMIT)

print(
    f"Done. {len(result.turns)} turns × {len(result.variants)} variants = {len(result.turns) * len(result.variants)} calls."
)

# %%

# %% [markdown]
# ## Render side-by-side
#
# Three columns per turn: prompt A, prompt B, recorded (live response
# from `sessions.db.turns`). Set `SHOW_RECORDED = False` in the config
# cell to drop the third column when reviewing model-vs-model only.
#
# Each turn's header expands a `<details>` block with the injected stack
# for that turn so each column's behaviour can be correlated with the
# context it saw.

# %% tags=["render"]
# Render — three-column HTML. Inline because layout/styling is per-eyeball,
# not a library concern.
import html as _html

from core.prompts.composers import compose_policy_message, compose_topic_card_message


def _column_html(label: str, response: str, *, accent: str = "#fafafa") -> str:
    return (
        f'<div style="flex:1; min-width:0; padding:0.5em; border:1px solid #ccc; '
        f'border-radius:4px; margin:0.25em; background:{accent};">'
        f'<h4 style="margin-top:0;">{_html.escape(label)}</h4>'
        f'<pre style="white-space:pre-wrap; word-break:break-word; font-size:0.85em;">'
        f"{_html.escape(response)}</pre></div>"
    )


_loaded_turns = {t.id: t for t in replay.turns(limit=TURN_LIMIT)}


def show_one(tr) -> None:
    src = _loaded_turns[tr.turn_id]
    topic_msg = compose_topic_card_message(src.topic_card) or "(empty)"
    policy_msg = compose_policy_message(src.policy)
    header = (
        f"### `{tr.turn_id}` (ordinal {tr.ordinal}) — intent: **{tr.intent or '-'}**\n\n"
        f"> {tr.user_text}\n\n"
        f"<details><summary>injected stack</summary>\n\n"
        f"- topic_content_id: `{src.topic_content_id or '(none)'}`\n"
        f"- topic_card_message:\n```\n{topic_msg}\n```\n"
        f"- policy_message:\n```\n{policy_msg}\n```\n"
        f"</details>"
    )
    display(Markdown(header))
    cols = [
        _column_html(label, tr.responses.get(label, "(missing)"))
        for label in result.variants
    ]
    if SHOW_RECORDED:
        cols.append(
            _column_html(
                f"recorded ({meta.main_agent_prompt_label or '?'})",
                tr.recorded_response or "(no recorded response)",
                accent="#f5f1e8",
            )
        )
    display(HTML(f'<div style="display:flex; flex-wrap:wrap;">{"".join(cols)}</div>'))


for tr in result.turns:
    show_one(tr)

# %% [markdown] tags=["act"]
# ## Reusing this notebook for future prompt changes
#
# 1. Drop the new variant at `packages/core/src/core/prompts/main_agent/<label>.md`.
# 2. In the config cell, set `PROMPT_B = "<new label>"` (keep `PROMPT_A` on the current production label).
# 3. Pick a representative session via the snippet below, set `SESSION_ID`,
#    re-run all cells.
# 4. Eyeball A vs B vs recorded.
#
# ```python
# import sqlite3
# with sqlite3.connect("/Users/cyyang/GitHub/newsletter-assistant/data/sessions.db") as con:
#     con.row_factory = sqlite3.Row
#     for r in con.execute('''
#         SELECT s.session_id, s.started_at, s.main_agent_prompt_label AS p, s.summary,
#                (SELECT COUNT(*) FROM turns t WHERE t.session_id = s.session_id AND t.role = 'user') AS user_turns
#         FROM sessions s
#         ORDER BY started_at DESC LIMIT 15
#     '''):
#         print(r["session_id"], r["started_at"][:19], "p=", r["p"], "u=", r["user_turns"], (r["summary"] or "")[:60])
# ```
#
# To test a different knob (policy rule, intent classifier, tool bindings):
# build a sibling notebook that reuses `SessionReplay` and `run_ab` with
# the appropriate substitution — see `packages/eval/src/eval/replay/`.
