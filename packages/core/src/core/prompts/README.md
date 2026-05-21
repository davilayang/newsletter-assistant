# Prompt families

Versioned markdown prompts shared across the OS. Two families today:

- **`main_agent/`** — the LiveKit voice agent's system prompt. Consumed by
  `services/agent/src/agent/agent.py` at import time. The `main_agent` slot
  in `packages/eval/src/eval/benchmark/__init__.py` is queued as a future
  A/B suite — when it lands, it loads from here too.
- **`extraction/`** — the sub-agent prompt that compresses fetched content
  into structured markdown sections + a Topic Card JSON block. Consumed by
  `services/agent/src/agent/tools/_common.py` at runtime and by
  `packages/eval/src/eval/benchmark/extraction/` for offline A/B
  prompt-iteration.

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
Results are `lru_cache`d, so each file is read at most once per process.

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
3. Map the family → field name in `_SETTINGS_FIELD_FOR_FAMILY` inside
   this package's `__init__.py`.
4. Update this README's families list above.

## Why this lives in `core/`

`core/` is the only shared package per CLAUDE.md's dependency rule —
`mcp/`, `agent/`, `knowledge/` never import from each other. Both prompt
families have at least one consumer outside `services/agent/`:
`extraction` is loaded by the eval harness today, and `main_agent` will
be once the queued `benchmark/main_agent/` suite ships. Living in
`core/` lets callers in `services/agent/`, `packages/eval/`, and future
scripts all reach the same files without circular imports.
