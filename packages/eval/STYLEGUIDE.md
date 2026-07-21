# newsletter-eval — style guide

Normative conventions for every eval surface under `src/eval/<category>/`.
Every category follows the same shape so the next person finding the right
surface — or building a new one — doesn't have to ask. One rule per axis. When
a surface must diverge, state why in its own category README, not by quietly
breaking the rule.

| Axis | Rule |
|---|---|
| **Fixtures** | If a category has YAML fixtures, they live in `src/eval/<category>/fixtures/`. One fixture home per category — no `tests/eval/fixtures/`, no top-level `scenarios/`. |
| **Docs** | Every load-bearing category has `src/eval/<category>/README.md`. The top-level `README.md` is the index — link out, don't duplicate. This file is the one exception: shared conventions live here, not copied per category. |
| **Tests** | Harness-shim entry points live in `tests/agent/` (per-category one shim, e.g. `test_llm_probes.py`). Module unit tests live in `tests/eval/`. |
| **Subject seam** | Score the *real* production seam via shared functions/composers (e.g. `agent.tools.grounding.compose_answer_instruction`, `core.prompts.composers`); never re-inline the call **and** the prompt. `verifier` / `agent_session` / `replay` import the shipped code so the eval measures what ships; `extraction` re-implements the call but still loads the real shared prompt. A local `get_prompt(...)` plus a hand-built instruction string is drift waiting to happen — a copy that silently diverges from prod. |
| **Arms** | A named-candidate registry (a dict of configs, `run_arm`, paired McNemar, an `arm` field) belongs **only** where you are *choosing* between candidates — a live A/B (`extraction --a/--b`, `replay.run_ab`). A *decided* single-subject regression harness (`verifier`) has no arms: one flow, scored against a golden set, compared to a committed baseline. Don't leave a finished decision race's multi-arm shape frozen into a standing regression floor. |
| **Run convention** | Match the run mode to the surface's purpose. A *decided-regression* harness runs via the **pytest shim + `poe` task** convention (`test-verifier`, `test-agent-session`, `test-llm-probe`), env-skipping when `.env.eval` is absent. An *iteration / forensic workbench* runs via a `python -m …` CLI or a notebook and dumps timestamped output to `results/`. A regression floor shipped only as a CLI is in the wrong bucket. |
| **Baseline / gate** | Where a surface enforces a floor, the floor is a **committed number** (a fixture or a small JSON) the shim asserts against — not a threshold re-derived at runtime. Report-only surfaces (observe-only tools, e.g. `verifier`'s `ask_about_content`) emit their rates and gate nothing live; say so in the category README. |
| **Mock boundary** (agent_session) | Mock at the fetcher (`core.fetcher.fetch_and_cache`), never at the `@function_tool` decorator — otherwise sub-agent extraction inside tool bodies can't fire. Both replay mode (YAML authors assistant `tool_calls`) and LLM-driven mode enforce the same boundary. |
