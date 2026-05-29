# `packages/eval/notebooks/`

Exploratory and operational jupyter workbenches. Not production code — no scheduled runs, no CI imports, excluded from deployed images (the `notebooks` extra is opt-in; Dockerfiles use `--no-dev` without `--extra notebooks`).

## Launch

```bash
uv run poe jupyter
```

Starts JupyterLab on `http://localhost:8888` with the `notebooks` extra installed (jupyterlab, jupyterlab-vim, jupyter-collaboration, jupyter-mcp-tools, ipykernel, pandas, matplotlib) and `JUPYTER_SERVER_TOKEN` from `.env` as the auth token. `Ctrl+C` twice to stop.

The `.env` token (`JUPYTER_SERVER_TOKEN=local-jupyter-dev-token` per `.env.example`) is a **localhost-only dev string**, not a secret. Don't expose port 8888 publicly.

## Jupyter MCP server (Claude Code integration, optional)

A local `.mcp.json` at the repo root can register a `jupyter` MCP server that lets Claude Code introspect a running notebook session — read cells, execute code, edit, etc. `.mcp.json` is **gitignored** (per-developer config, not team-shared); copy the template below into `.mcp.json` at the repo root to enable.

```json
{
  "mcpServers": {
    "jupyter": {
      "command": "uvx",
      "args": ["jupyter-mcp-server@latest"],
      "env": {
        "JUPYTER_URL": "http://localhost:8888",
        "JUPYTER_TOKEN": "local-jupyter-dev-token",
        "ALLOW_IMG_OUTPUT": "true"
      }
    }
  }
}
```

To use:

1. Drop the JSON above into `.mcp.json` at the repo root.
2. Run `uv run poe jupyter` in a terminal — starts JupyterLab on 8888 with the matching token.
3. Open Claude Code in the repo. First time, it prompts to approve the project's `.mcp.json` (`jupyter` server entry).
4. Approve. Claude Code can now invoke MCP tools against the running server.

The MCP server itself is launched via `uvx jupyter-mcp-server@latest` — no extra install needed.

## Inventory

### Naming convention

```
<mode>_<knob>__<scope>.ipynb
```

- **mode** — `ab` (variant compare) · `dump` (ground-truth inspection) · `sweep` (multi-N rollup) · `extract` (extraction-side experiment)
- **knob** — what varies: `prompt` · `policy` · `topic` · `model`; omit when `mode` covers it (e.g. `dump`)
- **scope** — replay span: `turn` · `session` · `multi`
- double `__` separates `knob` from `scope`

Reserved future slots: `ab_prompt__multi.ipynb` (cross-session prompt sweep), `extract_topic__content.ipynb` (re-extract & diff Topic Card), `dump__session.ipynb` (full-session prompt dump), `ab_model__turn.ipynb` (model snapshot drift).

### Inventory

| Notebook | Purpose |
|---|---|
| `ab_prompt__session.ipynb` | **Prompt-body A/B (session).** Three columns per turn: prompt A, prompt B, recorded live response from `sessions.db.turns`. Cumulative conversation history replay; injection stack matches `services/agent/src/agent/memory/context.py:inject_per_turn` (Topic → Profile → Policy, point-in-time Profile Card from `profile_attrs.valid_from/valid_to`). Config: `SESSION_ID`, `PROMPT_A`, `PROMPT_B`, `MODEL`, `TEMPERATURE`, `MAX_TOKENS`, `TURN_LIMIT`. Canonical surface for evaluating any future `main_agent` prompt change against production. Out-of-scope fidelity gaps listed in the notebook header (tool bindings, session-rejoin context, lens, session intent). |
| `ab_policy__session.ipynb` | **Policy / intent A/B (session).** Same substrate, swaps the override stack instead of the prompt. Three branches per turn: baseline, `reclassify_intent` (test alternate intent classes on matching turns), `rotate_anchor` (force a different Topic Card attribute after N consecutive repeats). Diagnostic metric: lock-rate. Use when production `policy_log` shows a sticky `hook_anchor` and you want to localise the fix (composer rule vs intent classifier vs prompt body). |
| `dump__turn.ipynb` | **Single-turn ground-truth dump.** Reconstructs the exact `list[Message]` production sent for one (session, turn ordinal), renders every system message with no truncation, fires it at the same model, prints SequenceMatcher + Word-Jaccard similarity against the recorded response, and surfaces OpenAI prompt-cache `hit_ratio` for re-run inspection. Config: `SESSION_ID`, `TURN_INDEX`, `MODEL`, `TEMPERATURE` (default `0.0`). |
| `dump_exact__turn.ipynb` | **Exact-replay variant of `dump__turn`.** Walks `sessions.db.turns` row-by-row (id ASC) instead of joining consecutive assistant rows. tool_call rows render as OpenAI-shape assistant messages with `tool_calls`; tool results are reconstructed from `raw_store.contents.content_md` + `topic_attrs` (since `sessions.db.turns` has zero `tool` role rows — audited 2026-05-29). Reference response = first `assistant` row after the target user row (not the joined post-tool prose). Useful for inspecting the literal generation-time view; lossy on tool results (reconstruction caveats listed in the notebook). Pairs with task #15 (persist sub-call LLM events locally). |
| `ab_subagent__turn.ipynb` | **Sub-agent instruction A/B (single content, N questions).** Loads one cached `contents.content_md`, fires N test questions (mix of literal-fact / synthesis / not-in-source shapes) through two `instruction` variants concurrently via `core.llm.call`, renders responses side by side with length + latency. Use when changing the sub-agent's response shape contract (e.g. `ask_about_content`, `extract_content`); reusable for any future `core.llm.call` instruction body change. Config: `CONTENT_ID`, `QUESTIONS`, `INSTRUCTION_A_TEMPLATE`, `INSTRUCTION_B_TEMPLATE`, `TEMPERATURE`, `MAX_TOKENS`. Eyeball-pass only; no scoring. Mix shapes deliberately — a single shape doesn't tell you whether the rubric generalises. |

## Conventions

- **No long-running cells in committed state.** Run, capture insight, `Edit → Clear All Outputs` before committing if outputs include large data or API responses.
- **Don't combine MCP cell ops with external `nbconvert --inplace` in the same session.** `jupyter-collaboration` keeps a CRDT representation that can diverge from the on-disk file when you `mcp__jupyter__insert_cell` / `delete_cell` and then run `jupyter nbconvert --clear-output --inplace` from a shell — cells silently disappear. Either stop the jupyter server first (`Ctrl+C` twice), or rebuild the notebook via `nbformat` from a Python script and re-run.
- **Workbenches test prompt *behaviour*, not infrastructure.** No automated scoring, no scenario regression — that's `eval.scenario` + `eval.benchmark/`. Notebook outputs are eyeball-pass only.
- **`.ipynb` files in this directory are whitelisted** by `.gitignore`'s `!packages/eval/notebooks/*.ipynb` rule. Notebooks elsewhere in the tree stay ignored.
- **Findings worth keeping** belong in `ai-findings/` (gitignored scratch) or — if they shift an architectural call — in the personal-knowledge-OS hub's `decisions.md`. The notebook itself is the reproducible source.

## When to add a notebook

Notebooks are for **offline, interactive, eyeball-pass workflows** — prompt comparison, dataset exploration, ad-hoc analytics. They are not:

- A scoring harness (use `packages/eval/src/eval/benchmark/`).
- A regression gate (use `packages/eval/scenarios/` + `pytest`).
- A production code path (notebooks are excluded from deployed images).
