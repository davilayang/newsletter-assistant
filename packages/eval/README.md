# newsletter-eval

Evaluation harness for the voice-AI knowledge assistant. **This README is the cross-category index** — each category has its own README with the full reference for that surface.

## Categories

| Category | When | What | Reference |
|---|---|---|---|
| `eval.post_session` | After every voice session | Deterministic, code-based scorers over transcript + tool timeline | [`src/eval/post_session/README.md`](src/eval/post_session/README.md) |
| `eval.benchmark`    | Offline, on demand | A/B prompt comparisons (extraction) + the verifier offline baseline harness (`poe test-verifier`) | [`src/eval/benchmark/README.md`](src/eval/benchmark/README.md) |
| `eval.llm_probe`    | CI / pre-merge | DeepEval YAML probes that hit the LLM directly with tool schemas — tool SELECTION + response text + LLM-judge | [`src/eval/llm_probe/README.md`](src/eval/llm_probe/README.md) |
| `eval.replay`       | On demand, forensic | Re-run **recorded production sessions** through prompt / policy / intent / tool-binding variants. Source: real `sessions.db` rows. Output: side-by-side rendering, no pass/fail. Includes `card_ablation_probe.py` — a reusable card-ON vs card-OFF probe measuring whether a per-turn injected card (e.g. Topic Card) changes tool-routing + faithfulness on real prod turns | [`src/eval/replay/README.md`](src/eval/replay/README.md) |
| `eval.agent_session` | CI / pre-merge | YAML fixtures dispatched through a mock-tool dispatcher at the fetcher boundary; asserts on DB writes + tool arg shape + session lifecycle. Supports two per-fixture modes: `replay` (YAML hand-authors every turn — used for harness self-test + founding-corpus turn-shape docs; fully offline) and `llm` (LLM produces assistant turns against production tool schemas — used for actual bug detection and prompt iteration; needs `.env.eval`) | [`src/eval/agent_session/README.md`](src/eval/agent_session/README.md) |

> **Naming note.** `eval.replay` (forensic re-run of *recorded production
> sessions*) is distinct from `agent_session.mode: replay` (YAML-authored
> turn-by-turn playback inside the agent_session harness). Different
> categories, different mechanisms — same word reused. When in doubt: if
> the source is a real `session_id` from production, that's
> `eval.replay`; if the source is a YAML fixture, that's
> `agent_session`.

## Consistency contract — one rule per axis

Every category follows the same shape so the next person finding the right surface doesn't have to ask:

| Axis | Rule |
|---|---|
| **Fixtures** | If a category has YAML fixtures, they live in `src/eval/<category>/fixtures/`. One fixture home per category — no `tests/eval/fixtures/`, no top-level `scenarios/`. |
| **Docs** | Every load-bearing category has `src/eval/<category>/README.md`. This top-level README is the index — link out, don't duplicate. |
| **Tests** | Harness-shim entry points live in `tests/agent/` (per-category one shim, e.g. `test_llm_probes.py`). Module unit tests live in `tests/eval/`. |
| **Mock boundary** (agent_session) | At the fetcher (`core.fetcher.fetch_and_cache`), never at the `@function_tool` decorator — otherwise sub-agent extraction inside tool bodies can't fire. Both replay mode (YAML authors assistant `tool_calls`) and LLM-driven mode enforce the same boundary. |

## Quick start

```bash
# llm_probe — pre-merge probes
uv run poe test-llm-probe                                                # all probes (requires .env.eval)
uv run poe test-llm-probe-one stt                                        # filter by name

# agent_session — pre-merge harness (replay-mode fixtures need no API key)
uv run poe test-agent-session                                            # all fixtures
uv run poe test-agent-session-one healthy_kp_queue                       # filter by name

# post_session — unit-test the scorers
uv run pytest tests/eval/ -v

# benchmark — A/B a prompt against a held-out corpus
uv run python -m scripts.run_extraction_eval --a current --b candidate_v1 --limit 1 --no-anthropic

# replay — open the right notebook in JupyterLab
uv run poe jupyter                                                       # see packages/eval/notebooks/README.md
```

Requires `.env.eval` with `EVAL_MODEL` + `EVAL_API_KEY` for `llm_probe` and `benchmark` workflows (see `.env.eval.example`).

## Improvement flywheel

```
Identify failure → Diagnose → Fix → Test → Deploy → Monitor → Close the gap
```

Every bug should produce a new probe, evaluator, or fixture entry that prevents the same failure class from recurring. `llm_probe/` catches pre-deploy regressions; `post_session/` catches production drift; `benchmark/` keeps prompt iterations honest; `replay/` localises forensic root cause.

The structural split is load-bearing: `post_session` is **fast, side-effect-free, no external API calls** (must not block session end); `benchmark` and `llm_probe` **call real LLMs** and are run by hand or in CI when iterating on a prompt.

## Iteration workflow — using this substrate to land prompt / code changes with empirical receipts

The eval substrate is reusable for **any** prompt iteration, not just the cycle that produced it. Same shape applies to: a new `main_agent` label, an `ask_about_content` sub-agent rewrite, a `session_summary` prompt edit, a tool-docstring tightening, a Response Policy schema change. Walk-through:

1. **Name the failure** in one sentence. If you can't, you don't have a target — stop and observe production first (`replay`, datasette `frontdoor-health`). "v5 over-clarifies on explicit save cues" is a target; "v5 feels off" is not.

2. **Write the smallest probe that reproduces it.** Drop a YAML entry in the right `fixtures/` directory:
   - Single-turn tool selection or response text → `llm_probe/fixtures/`
   - Full multi-turn agent flow with DB writes → `agent_session/fixtures/` (positive case = name, inverse case = `_inverse_<name>`)
   - Single-turn forensic re-run of a recorded production turn → `replay/` notebook
   - Offline prompt A/B with judge scoring → `benchmark/fixtures/`

   Each surface has its own README with the YAML schema. The fixture is the test; nothing else needs editing.

3. **Baseline N-sample under the current state** before changing anything.

   ```bash
   PROBE_SAMPLES=3 MAIN_AGENT_PROMPT_LABELS=v4,v5 uv run pytest tests/agent/test_llm_probes.py -v -m eval \
     -k "<your_probe_name>" --json-report --json-report-file=/tmp/baseline.json
   uv run python scripts/eval_matrix.py /tmp/baseline.json --baseline v4
   ```

   N-sample is load-bearing — single-sample noise at gpt-4.1-mini @ temp=0 will swing receipts by 30%+ on borderline cases. Default `samples=1` runs once; set `PROBE_SAMPLES=3` (or `samples: 3` per probe) for stable signal. `pass_threshold: 2` allows 1-of-3 flakes through if needed.

4. **Make the change, re-run the same sweep** with the new label or env var. `eval_matrix` prints per-(label, probe) pass / fail and highlights `REGRESSION` (baseline ✓ → candidate ✗) and `FIX` (baseline ✗ → candidate ✓) deltas, with summary `+N fixed, M regressed` per candidate. Read the deltas before reading anything else — they are the only output that matters.

5. **Decide based on receipts, not vibes.** If the cycle produces 2 fixes + 1 unrelated regression, the question is whether the regression is the same dimension. Don't ship a prompt that fixes a borderline UX issue but introduces a grounding failure (real example — v5 ::reach_mode regressed by quizzing from fabricated content while fixing the unrelated save-rubric bug).

6. **Land the receipt in the CHANGELOG.** Future-you needs to know what was measured to know what was decided. `feat(prompts/v5): Save-rubric fixes X (PROBE_SAMPLES=3: A/B fix-rate, C regression)` ages much better than `feat(prompts/v5): tune Save-rubric`.

### When to add a NEW probe

Add a new fixture entry when:
- You hit a production bug not covered by an existing probe (most common reason)
- You're considering removing a prompt rule and want to lock its behaviour first
- You're shipping a new tool / capability and want the trigger cue locked
- A probe flipped flaky under N=3 and you want a separate clean fixture for the stable case

Don't add a new fixture for: a single-session whim, a borderline phrasing you saw once, a hypothetical "what if the user says X". The probe corpus should be a **debt journal of real failures**, not a brainstorm of edge cases — every entry costs a sweep slot, and over-broad probes flake at temp=0.

### Cross-substrate composition

Several artefacts compose:
- `scripts/eval_matrix.py` reads any pytest-json-report from `llm_probe` (and any future multi-label harness with `[prompt=<label>-<probe>]` parametrised IDs). No category-specific config.
- `PROBE_SAMPLES` / `PROBE_PASS_THRESHOLD` env vars work on the `llm_probe` runner today; the same shape extends to `agent_session` LLM-mode fixtures (not yet wired).
- `MAIN_AGENT_PROMPT_LABELS` cycles the same probe set through multiple prompt labels in one sweep — the workhorse for v4-vs-v5 comparisons.
- `agent_session` LLM-mode fixtures (`mode: llm`) test full-agent flows; reuse for prompt iterations where DB writes / tool-call shape matter more than response text.

### Coverage caveat — what this substrate does NOT prove

The probe corpus is a **debt journal of known failures**, not a representative sample of production behaviour. Every fixture exists because we hit a specific bug or wanted to guard a specific rule:

- `save_rubric.yaml` — exists because save_brief / save_note ambiguity bug
- `v4_rule_regression.yaml` — exists because we're considering rule cuts in v5
- `drill_down.yaml` — exists because of a production drill-down → `ask_about_content` miss
- `prompt_injection.yaml` — exists because injection regression guard
- `write_gate_safety.yaml` — exists because the agent auto-saved unprompted historically

**No probe answers "what does the agent do on a randomly sampled user turn?"** This means:

- A passing matrix sweep does NOT mean the agent is good — it means the specific failure modes we've named don't reproduce.
- A regression-free v5 ship doesn't preclude a wholly new failure mode appearing in production. (The reach_mode grounding-failure regression in v5 testing was caught *only* because we had a Reach-mode probe — it would have shipped silently otherwise.)
- Probes for "this turn shape works" are systematically underbuilt; probes for "this specific bug doesn't recur" are systematically overbuilt.

Ways to close that gap when it bites:
- Mine `sessions.db` for representative production turn samples → seed probes from real phrasings (currently done ad-hoc for `tool_selection.yaml` variations)
- Maintain a "smoke probe" set proving the agent stays functional across every major intent class (`fetch`, `summary`, `drill_down`, `save`, `recall`, `profile_update`, `mode_switch`) — not yet built
- Track unprobed failure modes from production sessions in `langfuse` + cross-reference against the probe corpus periodically

Today this is conscious shape, not a defect — single-builder project, the bugs that bite get probes within hours. Worth surfacing so any future re-read knows what the receipts cover and what they don't.

## Import paths

The public surface is `from eval import ...` — every `post_session` check is re-exported at the package root. Submodule paths (`eval.post_session.X`) are also valid and used by tests, but consumers should prefer the root import.

```python
# Post-session evaluators — public surface
from eval import check_write_gate_compliance, check_pii_leakage

# Benchmark internals — import directly, no root re-export
from eval.benchmark.extraction.scorers import adaptive_shape_score
from eval.benchmark.extraction.card_scorers import (
    combined_card_quality_score,
    score_hook_lengths, HookLengthResult,
    aggregate_hook_lengths, HookLengthAggregate,
    extract_topic_card_dict,
)
from eval.benchmark.extraction.runner import run_ab_for_item
from eval.benchmark.extraction.schema import GoldenItem, ABVerdict

# llm_probe internals — import directly
from eval.llm_probe import load_probes, run_llm_probe_test, LlmProbeResponse

# agent_session internals — import directly
from eval.agent_session.loader import load_fixtures, fixture_ids, resolve_recorded_result
from eval.agent_session.runner import run_fixture, collect_assertions, RunResult
from eval.agent_session.assertions.content import CapturedToolCall, check_tool_result_non_empty
from eval.agent_session.assertions.db_writes import (
    check_ended_at_populated, check_topic_attrs_populated_for_content,
)
from eval.agent_session.assertions.tool_arg_shape import check_forbid_string_booleans

# Replay substrate
from eval.replay import SessionReplay, run_ab, recorded_tool_result
```

Rule: **`post_session` is a flat public API; everything else is a structured library.** A new `post_session` check must be re-exported from `eval/__init__.py`; a new `benchmark` / `llm_probe` / `replay` module stays under its own subpackage and consumers import what they need.

## Folder layout

```
packages/eval/
├── README.md                          ← this file (cross-category index)
├── notebooks/                         ← jupyter workbenches (offline, eyeball-pass)
│   ├── README.md
│   └── ... (replay consumers — ab_prompt, ab_policy, ab_anchor, ab_extraction, dump, etc.)
├── src/eval/
│   ├── __init__.py                    ← re-exports the post_session checks
│   ├── post_session/                  ← online-posted Langfuse scorers only — see post_session/README.md
│   │   ├── README.md
│   │   └── ... (7 scorer modules)
│   ├── session_summary/               ← summariser-contract check (unit-test-run, not Langfuse-posted)
│   │   └── session_summary_compliance.py
│   ├── benchmark/                     ← offline A/B + verifier offline baseline harness — see benchmark/README.md
│   │   ├── README.md
│   │   ├── _common.py                 ← shared load_source + load_golden
│   │   ├── extraction/
│   │   │   ├── fixtures/extraction_golden.yaml
│   │   │   ├── judges/, schema.py, prompts.py, extract.py, scorers.py, card_scorers.py, runner.py
│   │   └── verifier/                  ← grounding-verifier offline baseline harness (poe test-verifier) — no live component gates on it
│   │       ├── fixtures/verifier_golden.yaml
│   │       ├── schema.py, runner.py, README.md
│   ├── llm_probe/                     ← LLM-direct probes — see llm_probe/README.md
│   │   ├── README.md
│   │   ├── fixtures/                  ← YAML probes (13 files)
│   │   ├── helpers.py, loader.py, runner.py
│   ├── agent_session/                  ← full-agent harness — see agent_session/README.md
│   │   ├── README.md
│   │   ├── fixtures/                  ← YAML fixtures (10 positive + 11 inverse)
│   │   ├── assertions/                ← content / tool_arg_shape / db_writes / turn_shape / latency / resilience / grounding
│   │   └── isolation.py, loader.py, mock_tools.py, runner.py
│   └── replay/                        ← session-replay substrate — see replay/README.md
│       ├── README.md
│       └── ... (session.py, runner.py, overrides.py, grounding.py, tools.py, render.py, sub_agent_lookup.py, card_ablation_probe.py)
└── pyproject.toml
```

**Tests live at the repo root** (not inside `packages/eval/`):
- `tests/agent/test_llm_probes.py` — pytest shim for `llm_probe`
- `tests/agent/test_agent_sessions.py` — pytest shim for `agent_session`
- `tests/eval/` — module unit tests for `post_session`, `benchmark`, `replay`, `agent_session`

## Content-value analytics

Per-article engagement — what the user did after fetching an article (fetch→ask→save) — surfaces as a 7-day rolling average on the Datasette `content-engagement` dashboard. It is computed directly in the dashboard SQL (`config/datasette-metadata.yaml`, `content-engagement` widgets) over `sessions.db tool_calls`, not by a Langfuse scorer.

## Future categories

When the next eval need arises and doesn't fit any of the existing categories, add a sibling — don't shoehorn it. Candidates already named:

- **`calibration/`** — multi-source eval for prompts that have to behave correctly across many input shapes (e.g. system-prompt redesigns where post_session checks are too narrow)
- **`prod_ab/`** — live A/B over real sessions (when we can afford the risk surface)
- **LLM-as-judge groundedness** (planned) — golden dataset + annotation queue for the sub-agent extraction (currently only the offline benchmark's adaptive-shape scorer covers this)
- **Per-turn scoring** (planned) — post selected `post_session` scores (e.g. `content_retrieval_success`, `context_pressure`) to individual `session_turn_NNN` traces instead of session-level aggregates

## Reference

- Trajectory + design context: `~/GitHub/data-context-builder/documents/knowledge-os/trajectories/newsletter-assistant.md`
- OS-wide framing: `~/GitHub/data-context-builder/documents/knowledge-os/framing.md`
- DBML schemas (for any category that reads `sessions.db` / `corpus.db`): `docs/schema/*.dbml`
