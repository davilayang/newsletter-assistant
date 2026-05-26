# Marimo notebook style — house rules

Style guide for any future `packages/eval/notebooks/*.py` workbench. Derived from marimo's [key concepts](https://docs.marimo.io/getting_started/key_concepts/) + [quickstart](https://docs.marimo.io/getting_started/quickstart/#edit-notebooks) docs plus the lints `marimo check` enforces.

Read once when adding a new notebook. Apply `marimo check --fix <file>` before committing.

## File shape

Every notebook follows this skeleton:

```python
"""<one-paragraph module docstring — what this workbench is for>"""

import marimo

__generated_with = "<marimo version>"
app = marimo.App(width="medium")


@app.cell
def _():
    # imports + path setup
    ...
    return (var_a, var_b, ...)


@app.cell
def _(var_a, ...):
    # cell that consumes var_a
    ...
    return (...)


# more cells...


if __name__ == "__main__":
    app.run()
```

- One `marimo.App(...)` per file. Default `width="medium"`; use `"full"` only for matrix / table notebooks.
- `__generated_with` is updated by `marimo edit`; don't hand-edit.
- Keep the trailing `if __name__ == "__main__": app.run()` — required for `python notebook.py` script mode.

## Cell rules (load-bearing)

1. **Globals communicate; underscored names don't.** A name without a leading underscore (`prompts`, `results`, `ROOT`) is a global the reactive DAG tracks. A leading underscore (`_label`, `_PRIMARY_DB`, `_status`) is cell-local — invisible to other cells. **If you return a name from a cell, drop the underscore.** `_ROOT` returned won't wire to downstream cells; rename to `ROOT`.

2. **Each name has exactly one defining cell.** Marimo refuses notebooks where two cells define the same global. If you need to recompute a value, do it inside the cell that defines it (reassign within the same cell is fine).

3. **Cell parameters declare dependencies.** A cell that reads `ROOT` must accept `ROOT` as a function parameter. Don't import things twice across cells — import once in the setup cell and return them.

4. **Mutations stay inside the defining cell.** Marimo doesn't track runtime object mutations between cells. If cell A returns a dict and cell B mutates it, the DAG won't re-run dependents. Do the mutation in the same cell that builds the dict.

5. **The last expression renders.** The bare expression on the line above `return (...)` is what marimo displays. Bind to a `_status` variable + bare reference on the last line if you need conditional output:
   ```python
   if condition:
       _status = mo.md("done")
   else:
       _status = mo.md("waiting")
   _status
   return (...)
   ```

6. **Async runs via `asyncio.run(...)`.** Marimo cells aren't `async def`. To call an async helper, wrap with `asyncio.run(...)` inside the cell.

## Imports

- Setup cell (the first `@app.cell`) does *all* shared imports and returns the symbols other cells need.
- For worktree-relative imports of `packages/<x>/src`, add the dir to `sys.path` inside the setup cell:
  ```python
  _NOTEBOOK = Path(__file__).resolve()
  ROOT = _NOTEBOOK.parents[3]   # adjust depth per notebook location
  for _pkg in ("core", "knowledge"):
      _src = ROOT / "packages" / _pkg / "src"
      if str(_src) not in sys.path:
          sys.path.insert(0, str(_src))
  ```
- Don't `import marimo as mo` inside multiple cells. Once in setup, return `mo`, accept it as a parameter elsewhere.

## Markdown cells

- Use raw strings for blocks with backslashes: `mo.md(r"""...""")`.
- **Dedent markdown content to column 0** inside the triple-quote — `marimo check` fires `markdown-indentation` warnings when content is indented to match the Python block. `marimo check --fix` rewrites these in place.
- One-line markdown can stay on a single line: `mo.md("**Loaded:** ...")`.

## UI elements

- `mo.ui.run_button(...)`, `mo.ui.dropdown(...)`, etc. must be assigned to a global variable for marimo to wire reactivity.
- Read their value via `.value` in a *downstream* cell — the cell that creates the UI should not read its own `.value` (the value isn't bound until rendered).
- Gate expensive work on `if run_button.value:` in a downstream cell so the matrix only runs after the user clicks.

## Validation workflow

Run before committing:

```bash
uv run marimo check --fix packages/eval/notebooks/<name>.py
```

Manual smoke test:

```bash
uv run marimo edit packages/eval/notebooks/<name>.py
```

Headless export (sanity-check the reactive DAG resolves):

```bash
uv run marimo export script packages/eval/notebooks/<name>.py
```

## Dependency management

- `marimo` itself lives in the `dev` dependency group only — do not add to a production group. All `docker/*/Dockerfile`s use `uv sync --frozen --no-dev`, so dev deps are excluded from deployed images.
- Notebook-specific extra deps (e.g. `altair`, `polars`) follow the same rule: dev group, never production.
- Need `OPENAI_API_KEY` or similar? Source the project `.env` before launching:
  ```bash
  set -a; source .env; set +a; uv run marimo edit packages/eval/notebooks/<name>.py
  ```
  Workbenches that need keys should raise a clear `RuntimeError` if the env var is missing, not silently fail.

## When to add a notebook

Notebooks are for **offline, interactive, eyeball-pass workflows** — prompt comparison, dataset exploration, ad-hoc analytics. They are not:

- A scoring harness (use `packages/eval/src/eval/benchmark/`).
- A regression gate (use `packages/eval/scenarios/` + `pytest`).
- A production code path (notebooks are excluded from deployed images).

If a notebook produces a finding worth keeping, write the finding to `ai-findings/` (gitignored) or — if it shifts an architectural call — into the personal-knowledge-OS hub's `decisions.md`. The notebook itself stays as the reproducible source.
