# Prompt families

Versioned markdown prompts shared across the OS. Three families today:

- **`main_agent/`** — the LiveKit voice agent's system prompt. Consumed by
  `services/agent/src/agent/agent.py` at import time. The `main_agent` slot
  in `packages/eval/src/eval/benchmark/__init__.py` is queued as a future
  A/B suite — when it lands, it loads from here too.
- **`extraction/`** — the sub-agent prompt that compresses fetched content
  into structured markdown sections + a Topic Card JSON block. Consumed by
  `services/agent/src/agent/tools/_common.py` at runtime and by
  `packages/eval/src/eval/benchmark/extraction/` for offline A/B
  prompt-iteration.
- **`session_summary/`** — the post-session summariser prompt that produces
  the 5-8 sentence recap stored on `sessions.summary`. Consumed by
  `services/agent/src/agent/memory/summarize.py` at module import; audited
  by `packages/eval/src/eval/post_session/session_summary_compliance.py`.
  The `session_summary` slot in `packages/eval/src/eval/benchmark/__init__.py`
  is queued as a future A/B suite.

## File convention

One file per labelled version: `<label>.md` (e.g. `v1.md`, `v4.md`). The
label is whatever string appears in the relevant `Settings.*_prompt_label`
field (see `packages/core/src/core/config.py`).

A markdown design-notes header at the top of the file documents *why* this
version exists. Everything above the first `\n---\n` separator is metadata
and is stripped by the loader before the prompt reaches the LLM. Shape:

```
# v4 — add a structured Topic Card section

Two delta from `v3`.

**Changes:**

- ...

Everything below the horizontal rule is the prompt body. Everything above
it is design notes.

---

<PROMPT BODY STARTS HERE>
```

## Loader API

```python
from core.prompts import get_prompt

body = get_prompt("main_agent", "v1")          # explicit label
body = get_prompt("extraction", "current")     # resolves via Settings
```

`label="current"` resolves to `settings.<family>_prompt_label` at call
time — handy for eval CLIs A/B-ing against whatever production runs.
The loader doesn't cache: every call re-reads `settings` (so test
monkeypatching is observed immediately) and re-opens the file (each
~5KB read is invisible at the call rates this surface sees — agent
loads once at import, eval harness loads tens of times per run).

## Adding a new version

1. Drop `<label>.md` in the relevant family directory, including a
   design-notes header that names *what changed* and *why*.
2. Flip the corresponding `Settings.*_prompt_label` (env or config
   default) when ready to make it production.
3. Old versions stay on disk — they're the ablation baseline and the
   rollback target for the active label.

## Adding a new family

1. Drop a new subdirectory + at least one `<label>.md`.
2. Add a `Settings.*_prompt_label` field on `Settings` (default to the
   initial label).
3. Register the family → field name mapping inside this package's
   `loader.py` (the loader looks it up to resolve `"current"`).
4. Update this README's families list above.

## Composer functions (also exported from this package)

`composers.py` contains pure functions that turn card/policy state into
compact system-message blocks appended to `ChatContext`. No I/O, no LLM
calls. They live here — rather than in `services/agent/` — so both the
production agent path and `eval.replay` import the same contract without
a circular dependency.

Public symbols re-exported from `core.prompts`:

- `compose_profile_card_message(card)` — Profile Card → system-message block
- `compose_topic_card_message(card)` — Topic Card → system-message block
- `select_response_policy(intent, *, topic_card, profile_card, topic_content_id)` → `ResponsePolicy`
- `compose_policy_message(policy)` — `ResponsePolicy` → per-turn directive string
- `ResponsePolicy` — frozen dataclass (`opening_angle`, `hook_anchor`, `next_move_type`, `topic_content_id`)
- `HOOK_ANCHOR_FALLBACKS` — priority tuple used by `select_response_policy` and `eval.replay.overrides.rotate_anchor`

## Why this lives in `core/`

`core/` is the only shared package per CLAUDE.md's dependency rule —
`mcp/`, `agent/`, `knowledge/` never import from each other. Both prompt
families have at least one consumer outside `services/agent/`:
`extraction` is loaded by the eval harness today, and `main_agent` will
be once the queued `benchmark/main_agent/` suite ships. The composer
functions are similarly shared: the production agent and `eval.replay`
both need them. Living in `core/` lets all callers in
`services/agent/`, `packages/eval/`, and future scripts reach the same
files without circular imports.
