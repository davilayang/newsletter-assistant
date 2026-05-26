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

| Notebook | Purpose |
|---|---|
| `main_agent_prompt_ab.ipynb` | Side-by-side compare of `main_agent/v1.md` / `v2.md` / `v3.md`. `SOURCE = "synthetic"` runs 13 hand-crafted personalization-mix scenarios (Profile Card only). `SOURCE = "session"` + `SESSION_ID` replays a real production session's user turns with the **full live injection stack** — Profile Card + Topic Card (from `raw_store.db`) + Response Policy (from `sessions.db.policy_log`). Backs the lens-deprecation v3 decision (personal-knowledge-OS ADR-014). |
| `main_agent_session_ab.ipynb` | **Production-fidelity A/B.** Session-only (no synthetic mode), three columns per turn: prompt A, prompt B, and the recorded live response from `sessions.db.turns`. Point-in-time Profile Card (`profile_attrs.valid_from/valid_to`) + Topic Card + Response Policy — what the model saw at session time. Configuration block at the top: `SESSION_ID`, `PROMPT_A`, `PROMPT_B`, `MODEL`, `TEMPERATURE`, `MAX_TOKENS`, `TURN_LIMIT`. The canonical surface for evaluating any future `main_agent` prompt change against production. |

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
