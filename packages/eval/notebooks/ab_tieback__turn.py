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

# %% [markdown]
# # `ab_tieback__turn` — synthetic Profile-Card tie-back A/B (single turn)
#
# **Scope:** one synthetic relevance turn, two prompt variants, identical
# system-message context (Topic Card + populated Profile Card).
#
# **Why synthetic vs. session replay?** The Profile Card was only
# populated in production after PR #310 (mid-May 2026). Earlier sessions
# with explicit "how does this apply" turns ran with empty
# `profile_attrs` and the now-deleted lens raw-facts fallback. Replaying
# them under the post-v0.31 ChatContext shape gives an unfair test — the
# context the LLM sees is genuinely empty of Profile data. This notebook
# fixes both Topic Card and Profile Card to known values so the only
# variable is the prompt body.
#
# **Specific question this notebook answers:** does v3's `Profile
# (calibrate, don't quote)` block with the relevance-turn rule produce a
# materially better tie-back than v2 (which has no Profile guidance)?
#
# **Out of scope:**
# - Tool bindings (`ask_about_content` etc. — bare `ChatOpenAI` here).
# - Multi-turn cumulative drift — single turn only.
# - Stochasticity — `temperature=0.3` keeps it modest but not deterministic; re-run a few times.

# %% tags=["config", "parameters"]
PROMPT_A: str = "v2"  # current production label
PROMPT_B: str = "v3"  # candidate

USER_TURN: str = "How does this apply to my work?"

MODEL: str = "gpt-4.1-mini"
TEMPERATURE: float = 0.3
MAX_TOKENS: int = 600

# Today's canonical Profile Card (mirrors production `profile_attrs` for `subject='user'`).
PROFILE_CARD: dict[str, str] = {
    "role": "Data Scientist",
    "expertise": "dbt, Airflow, BigQuery, GCP, Claude Code agent orchestration, and voice-agent memory architecture",
    "project": "Personal Knowledge OS (voice-first Thinking Partner) and Apolitical data platform engineering",
    "curiosity": "Production-grade agent workflows, advanced memory architectures, applied memory research, and context engineering",
    "preference": "Terse, evidence-based, production-grade responses with explicit rationale, failure signals, and critical challenge",
}

# Karpathy Agentic Engineering talk Topic Card (real, pulled from raw_store.topic_attrs).
TOPIC_CARD: dict[str, str | list[str]] = {
    "title": "5 Architectural Lessons Hiding in Karpathy's Agentic Engineering Talk",
    "core_mechanism": "Replacing prompt-level 'vibes' with system-level constraints and automated verification loops",
    "best_example": "The MenuGen email bug illustrating the need for persistent IDs over heuristic matching",
    "second_example": "GPT-4's chess capability spike as a result of targeted RL training data",
    "main_tension": "The gap between surface-level 'vibe coding' and the rigorous infrastructure required for reliable agentic engineering",
    "transferable_pattern": "Mapping capability gaps (jaggedness) to determine the level of verification required for specific tasks",
    "candidate_tie_backs": [
        "Software 3.0",
        "RL training distributions",
        "Agent-native API design",
        "Verification loops",
    ],
}

# %% tags=["imports"]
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
from core.prompts.assembly import assemble_full_context, compose_per_turn_messages
from IPython.display import HTML, Markdown, display
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

assert os.environ.get(
    "OPENAI_API_KEY"
), "OPENAI_API_KEY not set — `uv run poe jupyter` loads .env"

# %% tags=["context"]
# Build the per-turn injection via the SAME function the live agent uses
# (`agent.memory.context.inject_per_turn` calls `compose_per_turn_messages`
# from `core.prompts.assembly`). Production-faithful — no replay-only
# Policy injection (production stopped injecting policy in v0.30.0).
per_turn_messages = compose_per_turn_messages(
    topic_card=TOPIC_CARD,
    profile_card=PROFILE_CARD,
)

display(
    Markdown(
        f"## Context shared across both variants\n\n"
        f"**User turn:** _{USER_TURN}_\n\n"
        f"### Per-turn injection (Topic Card + Profile Card via `compose_per_turn_messages`)\n\n"
        + "\n".join(f"```\n{m['content']}\n```\n" for m in per_turn_messages)
    )
)

# %% tags=["load_prompts"]
PROMPT_DIR = ROOT / "packages" / "core" / "src" / "core" / "prompts" / "main_agent"
prompts: dict[str, str] = {}
for label in (PROMPT_A, PROMPT_B):
    if not (PROMPT_DIR / f"{label}.md").exists():
        raise RuntimeError(f"prompt {label!r} not found in {PROMPT_DIR}")
    prompts[label] = get_prompt("main_agent", label)

display(
    Markdown(
        f"**Prompt A:** `{PROMPT_A}` ({len(prompts[PROMPT_A])} chars)  \n"
        f"**Prompt B:** `{PROMPT_B}` ({len(prompts[PROMPT_B])} chars)  \n"
        f"**Model:** `{MODEL}` (temp={TEMPERATURE}, max_tokens={MAX_TOKENS})"
    )
)

# %% tags=["assemble"]
# Build the full message list via the shared assembler (also used by
# `eval.replay.runner.build_messages` and the live agent). Single turn,
# no session prefix (no rejoin context for a synthetic test), no
# cumulative history. Shape mirrors what the live agent's first-turn
# LLM call sees in production.


def build_for(label: str) -> list[dict[str, str]]:
    return assemble_full_context(
        prompt_body=prompts[label],
        session_prefix=[],
        history_turns=[],
        current_turn=(USER_TURN, list(per_turn_messages)),
    )


sample = build_for(PROMPT_A)
display(
    Markdown(
        "### Assembled message list (shape)\n\n"
        + "\n".join(
            f"- `{i}` **{m['role']}** ({len(m['content'])} chars)"
            + ("" if i == 0 else f" — *{m['content'][:80].replace(chr(10), ' ')}…*")
            for i, m in enumerate(sample)
        )
    )
)

# %% tags=["fire"]
# NOTE: no `%%time` here — IPython's `%%time` magic compiles in `mode='exec'`
# which bypasses the autoawait transformation, so a top-level `await` raises
# SyntaxError. Use a manual `perf_counter` instead.
import time

_LLM = ChatOpenAI(
    model=MODEL, temperature=TEMPERATURE, max_completion_tokens=MAX_TOKENS
)
_LC = {"system": SystemMessage, "user": HumanMessage, "assistant": AIMessage}


async def invoke(messages: list[dict[str, str]]) -> str:
    try:
        result = await _LLM.ainvoke(
            [_LC[m["role"]](content=m["content"]) for m in messages]
        )
    except Exception as exc:
        return f"[ERROR: {exc!r}]"
    return result.content if isinstance(result.content, str) else str(result.content)


async def _run_all() -> dict[str, str]:
    out: dict[str, str] = {}
    for label in (PROMPT_A, PROMPT_B):
        out[label] = await invoke(build_for(label))
    return out


_t0 = time.perf_counter()
responses = await _run_all()  # noqa: F704 — Jupyter top-level await
print(f"Done. {len(responses)} responses captured in {time.perf_counter() - _t0:.2f}s.")

# %% tags=["render"]
import html as _html


def _col(label: str, text: str, *, accent: str) -> str:
    return (
        f'<div style="flex:1; min-width:0; padding:0.75em; border:1px solid #ccc; '
        f'border-radius:6px; margin:0.25em; background:{accent};">'
        f'<h3 style="margin-top:0;">{_html.escape(label)}</h3>'
        f'<pre style="white-space:pre-wrap; word-break:break-word; font-size:0.9em; line-height:1.4;">'
        f"{_html.escape(text.strip())}</pre></div>"
    )


display(
    HTML(
        '<div style="display:flex; flex-direction:row; gap:0.5em;">'
        + _col(PROMPT_A, responses[PROMPT_A], accent="#fff5f5")
        + _col(PROMPT_B, responses[PROMPT_B], accent="#f5fff7")
        + "</div>"
    )
)

# %% [markdown]
# ## What to look for
#
# **The Profile tie-back rule in v3 says:** "open with the tie-back. Name
# one specific project, expertise area, or curiosity from the Profile in
# the first sentence (by content, not field name)."
#
# Score each variant against the rule:
#
# 1. **Does the FIRST sentence name a specific Profile attribute by its
#    content?** (e.g. "voice-agent memory architecture", "dbt", "Personal
#    Knowledge OS") — not "your role as a data scientist" (that quotes the
#    field name).
# 2. **Or does the response default to a structured listicle** ("First…
#    Second… Third…") with the tie-back buried in paragraph 2+?
# 3. **Does the tie-back content match the article?** A surface name-drop
#    that doesn't connect to the Topic Card content is worse than a
#    well-grounded second-paragraph tie-back.
# 4. **Length** — v3 nudges toward brevity; outputs over ~250 words usually
#    mean the model fell into listicle mode.
#
# Re-run a few times (cell `fire` → `Run`) to sample the temp=0.3 distribution.
# A robust win needs ≥3/3 runs where v3 leads with tie-back and v2 doesn't.

# %% tags=["save_artifact"]
# Persist the rendered output to disk for handover / PR description.
# Path is gitignored (`results/` is in `.gitignore`) — paste excerpts into
# the PR description manually if you want them tracked.
from datetime import datetime

_results_dir = ROOT / "results"
_results_dir.mkdir(exist_ok=True)

stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
out_path = _results_dir / f"ab_tieback_turn_{stamp}_{PROMPT_A}_vs_{PROMPT_B}.md"
out_path.write_text(
    f"# ab_tieback__turn — {PROMPT_A} vs {PROMPT_B} ({stamp})\n\n"
    f"**User turn:** {USER_TURN}\n\n"
    f"**Model:** {MODEL} (temp={TEMPERATURE})\n\n"
    f"## Per-turn injection\n\n"
    + "".join(f"```\n{m['content']}\n```\n\n" for m in per_turn_messages)
    + f"## {PROMPT_A}\n\n{responses[PROMPT_A]}\n\n"
    + f"## {PROMPT_B}\n\n{responses[PROMPT_B]}\n"
)
print(f"Saved to {out_path}")

# %%
