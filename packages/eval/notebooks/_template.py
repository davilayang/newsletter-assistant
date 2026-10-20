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
#     display_name: Python 3
#     language: python
#     name: python3
# ---

# %% [markdown] tags=["header"]
# # `<mode>_<knob>__<scope>` — one-line purpose
#
# Replace this header when copying the template. Cover four things:
#
# - **What this workbench answers.** One sentence.
# - **Substrate it builds on.** Bench / replay / scenario / raw stores.
# - **Out-of-scope fidelity gaps.** Anything the substrate cannot model (tool bindings,
#   session intent…).
# - **Decision the output supports.** Eyeball-pass? Score-driven? What ships if the
#   answer is positive?

# %% tags=["config", "parameters"]
# Single source of truth for every dial — papermill injects overrides into this cell
# (the `parameters` tag is mandatory; do not rename).
SESSION_ID = ""
CONTENT_ID = ""
MODEL = "gpt-4.1-mini"
TEMPERATURE = 0.0
MAX_TOKENS = 800
VARIANTS: dict[str, dict] = {
    # "baseline":   {...},
    # "candidate":  {...},
}
RESULTS: dict = {}  # The ONE dict every later cell appends to.

# %% tags=["imports"]
import asyncio
import os
import sys
from pathlib import Path

# Workspace + .env loaded once per kernel
REPO_ROOT = Path.cwd().resolve()
while not (REPO_ROOT / "pyproject.toml").exists() and REPO_ROOT != REPO_ROOT.parent:
    REPO_ROOT = REPO_ROOT.parent
for sub in ("packages/eval/src", "packages/core/src", "packages/knowledge/src"):
    p = str(REPO_ROOT / sub)
    if p not in sys.path:
        sys.path.insert(0, p)

# %% tags=["load"]
# Read fixtures / sessions / contents. Read-only — do not mutate stores from a
# workbench.

# %% tags=["adapter"]
# Bridge from raw input to the canonical assembly surface.
# Always route through `core.prompts.assembly` (or
# `eval.session_replays.runner._per_turn_injection`) — never hand-roll a
# `build_messages` here, that's how composer drift creeps in.

# %% tags=["fire"]
# Issue the LLM / judge calls per variant.
# Cache discipline: pass a stable `prompt_cache_key` like
#     f"nb::{NOTEBOOK_STEM}::{variant}::{content_id}"
# Re-runs within the 5-min TTL hit the input-token cache; cross-variant calls share
# the system prefix slot.

# %% tags=["render"]
# Side-by-side rendering (Markdown / IPython.display) — N+1 columns when the
# substrate has a recorded anchor leg. Don't compress to one cell with print().

# %% tags=["score"]
# Numeric verdicts: deterministic scorers first (lock-rate, hook-length, similarity)
# then LLM judges if applicable. Preserve subscores — no rounded composite.

# %% [markdown] tags=["act"]
# ## Act
#
# What ships if the result is positive, what changes if it is negative. Findings worth
# keeping go in local gitignored scratch; the notebook itself is the reproducible
# source.
