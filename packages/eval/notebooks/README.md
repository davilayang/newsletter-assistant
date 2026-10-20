# `packages/eval/notebooks/`

Exploratory and operational jupyter workbenches. Not production code — no scheduled
runs, no CI imports, excluded from deployed images (the `notebooks` extra is opt-in;
Dockerfiles use `--no-dev` without `--extra notebooks`).

## Launch

```bash
uv run poe jupyter
```

Starts JupyterLab on `http://localhost:8888` with the `notebooks` extra installed
(jupyterlab, jupyterlab-vim, jupyter-collaboration, jupyter-mcp-tools, ipykernel,
jupytext, papermill, pandas, matplotlib) and `JUPYTER_SERVER_TOKEN` from `.env` as the
auth token. `Ctrl+C` twice to stop.

The `.env` token (`JUPYTER_SERVER_TOKEN=local-jupyter-dev-token` per `.env.example`) is
a **localhost-only dev string**, not a secret. Don't expose port 8888 publicly.

### Poe shortcuts (jupytext + papermill)

| Task | Use it for | Wraps |
|---|---|---|
| `uv run poe nb-sync <file>` | After editing a `.py` externally (vim, find-replace), push back into the paired `.ipynb`. Works either direction. | `jupytext --sync` |
| `uv run poe nb-run <input> <output> [-p/-r/-y …]` | Batch-run a notebook with the `newsletter-eval` kernel pre-set. Pass everything papermill takes. | `papermill -k newsletter-eval --no-progress-bar` |

**One-time setup (per machine).** Before the first `nb-run`, register the kernel:

```bash
uv run --extra notebooks python -m ipykernel install --user --name newsletter-eval
```

Otherwise papermill fails with `NoSuchKernel`. Same kernel is used by JupyterLab when
you launch via `poe jupyter` — registering it once covers both surfaces.

## Jupyter MCP server (Claude Code integration, optional)

A local `.mcp.json` at the repo root can register a `jupyter` MCP server that lets
Claude Code introspect a running notebook session — read cells, execute code, edit, etc.
`.mcp.json` is **gitignored** (per-developer config, not team-shared); copy the template
below into `.mcp.json` at the repo root to enable.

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
2. Run `uv run poe jupyter` in a terminal — starts JupyterLab on 8888 with the matching
   token.
3. Open Claude Code in the repo. First time, it prompts to approve the project's
   `.mcp.json` (`jupyter` server entry).
4. Approve. Claude Code can now invoke MCP tools against the running server.

The MCP server itself is launched via `uvx jupyter-mcp-server@latest` — no extra install
needed.

## Inventory

### Naming convention

```
<mode>_<knob>__<scope>.ipynb
```

- **mode** — `ab` (variant compare) · `dump` (ground-truth inspection) · `sweep`
  (multi-N rollup) · `extract` (extraction-side experiment)
- **knob** — what varies: `prompt` · `policy` · `topic` · `model`; omit when `mode`
  covers it (e.g. `dump`)
- **scope** — replay span: `turn` · `session` · `multi`
- double `__` separates `knob` from `scope`

Reserved future slots: `ab_prompt__multi.ipynb` (cross-session prompt sweep),
`extract_topic__content.ipynb` (re-extract & diff Topic Card), `dump__session.ipynb`
(full-session prompt dump), `ab_model__turn.ipynb` (model snapshot drift).

### Inventory

| Notebook | Purpose |
|---|---|
| `ab_prompt__session.ipynb` | **Prompt-body A/B (session).** Three columns per turn: prompt A, prompt B, recorded live response reconstructed from `sessions.db.events` (legacy `turns` shape via `session_store.get_session_turns`). Cumulative conversation history replay; eval-only per-turn card stack (Topic → Profile → Policy, point-in-time Profile Card from `profile_attrs.valid_from/valid_to`); production sends no per-turn cards. Config: `SESSION_ID`, `PROMPT_A`, `PROMPT_B`, `MODEL`, `TEMPERATURE`, `MAX_TOKENS`, `TURN_LIMIT`. Canonical surface for evaluating any future `main_agent` prompt change against production. Out-of-scope fidelity gaps listed in the notebook header (tool bindings, session-rejoin context, session intent). |
| `ab_policy__session.ipynb` | **Policy / intent A/B (session).** Same substrate, swaps the override stack instead of the prompt. Three branches per turn: baseline, `reclassify_intent` (test alternate intent classes on matching turns), `rotate_anchor` (force a different Topic Card attribute after N consecutive repeats). Diagnostic metric: lock-rate. Use when production `policy_log` shows a sticky `hook_anchor` and you want to localise the fix (composer rule vs intent classifier vs prompt body). |
| `ab_anchor__session.ipynb` | **Anchor-mechanism measurement (session).** 4-leg A/B: `leg1_current` (production composer, anchor suppressed), `leg2_anchor_on` (pre-hotfix shape — anchor re-emitted), `leg3_no_policy` (policy injection suppressed entirely), `leg4_notion` (no policy injection + v4-no-policy prompt body — faithful simulation of the Notion idea). Each leg carries its own `(composer_fn, prompt_label)` pair; `_prompt_for(label)` caches bodies across the iteration loop. Monkey-patch is single-module (`composers.compose_policy_message`) — assembly calls composers via module-attribute lookup so one patch propagates everywhere. Includes an ad-hoc 3-dimension richness judge (specificity / focus / fit) for per-turn scoring. Use when deciding whether anchor injection earns its keep vs. deletion or full policy suppression. |
| `ab_extraction__session.ipynb` | **Extraction-shape A/B (session render window).** Pins the prompt (`v4` production) and varies Topic Card shape across four variants: `control` (Topic Card as-is from `corpus.topic_attrs`), `entities` (adds `entities_mentioned: [...]` from a hand-curated fixture), `meta_note` (prepends a `_note:` disclaimer that Topic Card is highlights-only), `section_markers` (rewrites every field with `[exhaustive]` / `[highlights]` prefix). Tool bindings active: `ask_about_content` + `save_note` via the OpenAI SDK so the decisive signal (does the model fire the drill-down tool?) appears in `TurnResponse.tool_calls`. After the run, call `judge_variants_batch` from `eval.session_replays.grounding` to validate that variants marked as fixes are actually grounded in source material rather than confabulating. Config: `SESSION_ID`, `MODEL`, `RENDER_FROM_ORDINAL`, `RENDER_TO_ORDINAL`, `ENTITY_LIST_BY_CONTENT` (hand-curate per session), `EXHAUSTIVE_FIELDS`. Starts with `replay.preflight(render_window=...)` to abort before burning API budget if any Topic Card is empty (catches stale-dump failure). Use when diagnosing Summary Exhaustivity Bias: agent denies topic presence based on Topic Card silence without calling `ask_about_content`. |
| `ab_shape__session.ipynb` | **Synthesis-turn shape parking-gate test.** Forks `ab_anchor__session.ipynb` with the same 4-leg `(composer_fn, prompt_label)` config; filters turns by `policy_log.intent in {connection, comparison, critique}` so only synthesis turns are scored. Two scoring layers: deterministic shape signals (`numbered_lines` via `^\s*\d+\.\s`, `bullet_lines` via `^\s*[-*•]\s`, paragraph count via `\n\n`-split, char count) and a binary LLM judge (`is_paragraph` 1 = focused prose, 0 = list-shape disguised or explicit). Decision rule: leg4 paragraph-rate ≥67% AND within 10 pts of leg1 → parking gate lifts. Use when verifying a prompt-body change that removes a per-turn injection doesn't collapse synthesis responses into numbered/bulleted lists. |
| `dump__turn.ipynb` | **Single-turn ground-truth dump.** Reconstructs the exact `list[Message]` production sent for one (session, turn ordinal), renders every system message with no truncation, fires it at the same model, prints SequenceMatcher + Word-Jaccard similarity against the recorded response, and surfaces OpenAI prompt-cache `hit_ratio` for re-run inspection. Config: `SESSION_ID`, `TURN_INDEX`, `MODEL`, `TEMPERATURE` (default `0.0`). |
| `dump_exact__turn.ipynb` | **Exact-replay variant of `dump__turn`.** Walks the legacy-shaped turn rows in order (via `SessionReplay.turns_with_tool_results()`, reconstructed from `sessions.db.events` joined to `tool_calls`) instead of joining consecutive assistant rows. tool_call rows render as OpenAI-shape assistant messages with `tool_calls`; post-cutover sessions read the tool return verbatim from the `events`+`tool_calls` join, so no `corpus`-reconstruction fallback fires for them. Reference response = first `assistant` row after the target user row (not the joined post-tool prose). Useful for inspecting the literal generation-time view; lossy on tool results for legacy rows that never persisted a provider call id (reconstruction caveats listed in the notebook). Pairs with task #15 (persist sub-call LLM events locally). |
| `ab_subagent__turn.ipynb` | **Sub-agent instruction A/B (single content, N questions).** Loads one cached `contents.content_md`, fires N test questions (mix of literal-fact / synthesis / not-in-source shapes) through two `instruction` variants concurrently via `core.llm.call`, renders responses side by side with length + latency. Use when changing the sub-agent's response shape contract (e.g. `ask_about_content`, `extract_content`); reusable for any future `core.llm.call` instruction body change. Config: `CONTENT_ID`, `QUESTIONS`, `INSTRUCTION_A_TEMPLATE`, `INSTRUCTION_B_TEMPLATE`, `TEMPERATURE`, `MAX_TOKENS`. Eyeball-pass only; no scoring. Mix shapes deliberately — a single shape doesn't tell you whether the rubric generalises. |
| `dump_verify__session.ipynb` | **Grounding lexical-baseline replay (deterministic, no LLM).** The processing-axis workbench for the reparked `ask_about_content` grounding check. `ask_about_content` itself is observe-only in production now (no in-tool gate) — this notebook replays historical recorded verify calls in a session from `sessions.db.core_llm_calls` (numbered source + returned `ContentAnswer`, whose cited items are `statements`) and re-runs the offline lexical baseline (`verify_grounding` / `classify_outcome` / `render_verified_reply`, now living in `packages/eval/src/eval/grader_validation/verifier/lexical_baseline.py`) — zero API cost, deterministic, so a pure *processing* change (boundary/normalisation tweak in `lexical_baseline.py`) shows exactly which outcomes it flips against real recorded content. Per-statement trace (`statement_trace`) names which entity/number missed which cited unit (surfaces markdown / boundary / under-citation causes). Edit `lexical_baseline.py` → re-run → watch flips; `git stash` toggles before/after. Sibling to `ab_subagent__turn.ipynb` (the prompt axis, which re-calls the sub-agent). Config: `SESSION_ID`, `CALLER_NAME`, `SESSIONS_DB` (prod snapshot — mind the WAL). Eyeball-pass; deterministic guarantees are locked in `tests/agent/test_grounding.py`. |
| `ab_tieback__turn.ipynb` | **Profile-Card tie-back A/B (synthetic, multi-case).** Synthetic substrate for testing whether a `main_agent` prompt variant produces the right Profile-Card tie-back shape on relevance turns. Fixes Profile Card + Topic Card + user turn from a config-cell `CASES` list (5 cases shipped: direct relevance, indirect topical anchor, semantic relevance without trigger word, weak cross-domain bridge, pure exploration) and runs each through both prompts. Production-faithful: message assembly via `core.prompts.assembly.assemble_full_context` + `compose_per_turn_messages`. Use when iterating on Profile / Topic guidance in main_agent prompts; pairs with the cross-domain-tie-back limit logged as a Notion bug. Eyeball-pass only; no scoring. |

## Style guide

New notebooks start from `_template.ipynb` (9 tagged cells, fixed order). Hard rules:

1. **Cell order is fixed.**
   `header → config → imports → load → adapter → fire → render → score → act`. Each cell
   carries a single tag matching its slot; the `config` cell additionally carries the
   `parameters` tag (papermill convention — required for batch parameterised runs, do
   not rename).
2. **One `RESULTS` dict.** Declared in `config`, mutated by `fire` / `score`, read by
   `render`. No second mutable state pool.
3. **No hand-rolled `build_messages`.** Always route through `core.prompts.assembly` or
   `eval.session_replays.runner._per_turn_injection`. Hand-rolled message assembly is
   how composer drift creeps in silently.
4. **Cache key convention.** `f"nb::{NOTEBOOK_STEM}::{variant}::{content_id}"` on every
   LLM call. The provider TTL is 5 min — keys must be stable across the iteration loop
   or the loop pays input tokens every cell re-run.
5. **Outputs cleared before commit.** `Edit → Clear All Outputs`, save, then commit. The
   jupytext `.py` pair carries the source of truth for PR review; large output JSON in
   `.ipynb` bloats the diff. *(TODO — automation: a `poe nb-strip` task is on hold
   pending a decision on where output artefacts live long-term. Two candidates: (a) an
   external runs DB keyed by `(notebook_stem, timestamp, params_hash)` so anyone can
   query past runs; (b) a per-run markdown digest written to a gitignored local scratch
   directory, locally searchable. Until that lands, manual clear-outputs + paste numbers
   into the PR description is the convention — see PR #336 validation gate for the
   pattern.)*
6. **Shared helpers — promote when ≥3 notebooks duplicate.** Earlier than that, copy the
   snippet; pretending two near-copies should already be a helper produces premature
   abstractions.

### Reviewable diffs via jupytext

Every committed `.ipynb` should pair with a sibling `.py` in `py:percent` format. **Both
sides are editable** — JupyterLab is the working surface; the `.py` is editable from any
editor (vim, VS Code, etc.) for diff-heavy work like find-replace across all notebooks.
JupyterLab's jupytext extension keeps both in sync on save automatically. After editing
the `.py` externally, run `uv run poe nb-sync <file>` to push the change back into the
`.ipynb`. PRs review the `.py`.

One-time setup per notebook:

```bash
uv run --extra notebooks jupytext --set-formats ipynb,py:percent packages/eval/notebooks/<file>.ipynb
```

To remove pairing (rare — usually only when retiring a notebook):
`uv run --extra notebooks jupytext --set-formats ipynb <file>.ipynb` then delete the
orphan `.py`.

### Parameterised batch runs via papermill

The `config` cell's `parameters` tag is what papermill injects overrides into. Run any
session-scoped workbench across N sessions without rewriting it as a Python script:

```bash
uv run poe nb-run packages/eval/notebooks/ab_prompt__session.ipynb \
    /tmp/out_session_xyz.ipynb \
    -p SESSION_ID newsletter-3d6074d653fb -p PROMPT_A v7 -p PROMPT_B v8
```

**Parameter coercion gotcha** — `-p` infers types, so a session ID like `2026053114213`
lands as an `int` and a content_id with leading zeros loses them. Use `-r` (raw) to
force strings: `-r SESSION_ID 2026053114213`. Use `-y` for dict / list params with
inline YAML.

**Inspecting the output** — papermill writes a real `.ipynb` with each cell's execution
result inline. Open it in JupyterLab to scrub, or
`uv run --extra notebooks jupyter nbconvert --to script /tmp/out_session_xyz.ipynb` to
dump as `.py`. Papermill exits non-zero on the first failing cell (fails-loud); for CI
add `--no-progress-bar` to keep logs clean.

### Caveats

1. **Enforce `py:percent`.** Other jupytext formats (`light`, `markdown`) do not carry
   cell tags reliably — pinning the format via `--set-formats ipynb,py:percent` keeps
   the `config` / `parameters` / `render` tags intact across round-trip.
2. **Register the kernel before first papermill run** — see `## Launch → Poe shortcuts`
   for the one-line setup. `poe nb-run` does *not* self-heal; if you skip the install
   step, the first invocation fails with `NoSuchKernel`.
3. **Post-papermill sync:** `uv run jupytext --sync <file>.ipynb` so the `.py` pair
   carries the updated outputs; pass `--strip-output` if you want to keep diffs clean
   instead.
4. **CRDT edge case:** `jupyter-collaboration`'s async file manager may need *Reload
   from Disk* if the debounce missed a save — known upstream edge case, manual recovery.

## Conventions

- **No long-running cells in committed state.** Run, capture insight,
  `Edit → Clear All Outputs` before committing if outputs include large data or API
  responses.
- **Don't combine MCP cell ops with external `nbconvert --inplace` in the same
  session.** `jupyter-collaboration` keeps a CRDT representation that can diverge from
  the on-disk file when you `mcp__jupyter__insert_cell` / `delete_cell` and then run
  `jupyter nbconvert --clear-output --inplace` from a shell — cells silently disappear.
  Either stop the jupyter server first (`Ctrl+C` twice), or rebuild the notebook via
  `nbformat` from a Python script and re-run.
- **Workbenches test prompt *behaviour*, not infrastructure.** No automated scoring, no
  probe regression — that's `eval.merge_gates.turn_decisions`. Notebook outputs are
  eyeball-pass only, and for offline A/B they are the only surface there is.
- **`.ipynb` files in this directory are whitelisted** by `.gitignore`'s
  `!packages/eval/notebooks/*.ipynb` rule. Notebooks elsewhere in the tree stay ignored.
- **Findings worth keeping** belong in local gitignored scratch or — if they shift an
  architectural call — in the personal-knowledge-OS hub's `decisions.md`. The notebook
  itself is the reproducible source.

## When to add a notebook

Notebooks are for **offline, interactive, eyeball-pass workflows** — prompt comparison,
dataset exploration, ad-hoc analytics. They are not:

- A regression gate (use `packages/eval/src/eval/merge_gates/turn_decisions/fixtures/` +
  `pytest`).
- A production code path (notebooks are excluded from deployed images).
