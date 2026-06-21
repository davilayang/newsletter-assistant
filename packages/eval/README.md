# newsletter-eval

Evaluation harness for the voice-AI knowledge assistant. **This README is the cross-category index** — each category has its own README with the full reference for that surface.

## Categories

| Category | When | What | Reference |
|---|---|---|---|
| `eval.post_session` | After every voice session | Deterministic, code-based scorers over transcript + tool timeline | [`src/eval/post_session/README.md`](src/eval/post_session/README.md) |
| `eval.benchmark`    | Offline, on demand | A/B prompt comparisons with LLM-as-judge for prompt iteration | [`src/eval/benchmark/README.md`](src/eval/benchmark/README.md) |
| `eval.llm_probe`    | CI / pre-merge | DeepEval YAML probes that hit the LLM directly with tool schemas — tool SELECTION + response text + LLM-judge | [`src/eval/llm_probe/README.md`](src/eval/llm_probe/README.md) |
| `eval.replay`       | On demand, forensic | Re-run **recorded production sessions** through prompt / policy / intent / tool-binding variants. Source: real `sessions.db` rows. Output: side-by-side rendering, no pass/fail | [`src/eval/replay/README.md`](src/eval/replay/README.md) |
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
│   ├── post_session/                  ← runtime scorers — see post_session/README.md
│   │   ├── README.md
│   │   └── ... (23 modules)
│   ├── benchmark/                     ← offline prompt A/B — see benchmark/README.md
│   │   ├── README.md
│   │   └── extraction/
│   │       ├── fixtures/extraction_golden.yaml
│   │       ├── judges/, schema.py, prompts.py, extract.py, scorers.py, card_scorers.py, runner.py
│   ├── llm_probe/                     ← LLM-direct probes — see llm_probe/README.md
│   │   ├── README.md
│   │   ├── fixtures/                  ← YAML probes (10 files)
│   │   ├── helpers.py, loader.py, runner.py
│   ├── agent_session/                  ← full-agent harness — see agent_session/README.md
│   │   ├── README.md
│   │   ├── fixtures/                  ← YAML fixtures (6 positive + 12 inverse)
│   │   ├── assertions/                ← content / tool_arg_shape / db_writes / turn_shape / latency / resilience / grounding
│   │   └── isolation.py, loader.py, mock_tools.py, runner.py
│   └── replay/                        ← session-replay substrate — see replay/README.md
│       ├── README.md
│       └── ... (session.py, runner.py, overrides.py, grounding.py, tools.py, render.py, sub_agent_lookup.py)
└── pyproject.toml
```

**Tests live at the repo root** (not inside `packages/eval/`):
- `tests/agent/test_llm_probes.py` — pytest shim for `llm_probe`
- `tests/agent/test_agent_sessions.py` — pytest shim for `agent_session`
- `tests/eval/` — module unit tests for `post_session`, `benchmark`, `replay`, `agent_session`

## Content-value analytics

`post_session/content_value_chain.py` scores per-article engagement — what the user did after fetching an article — and surfaces as a 7-day rolling average on the Datasette `content-engagement` dashboard rather than as a Langfuse score. Full table in [`src/eval/post_session/README.md`](src/eval/post_session/README.md).

## Future categories

When the next eval need arises and doesn't fit any of the existing categories, add a sibling — don't shoehorn it. Candidates already named:

- **`calibration/`** — multi-source eval for prompts that have to behave correctly across many input shapes (e.g. system-prompt redesigns where post_session checks are too narrow)
- **`prod_ab/`** — live A/B over real sessions (when we can afford the risk surface)
- **LLM-as-judge groundedness** (planned) — golden dataset + annotation queue for the sub-agent extraction (currently only the offline benchmark's adaptive-shape scorer covers this)
- **Per-turn scoring** (planned) — post selected `post_session` scores (voice_brevity, chat_response_fitness, speech_fluency, content_retrieval_success, workflow_adherence) to individual `session_turn_NNN` traces instead of session-level aggregates

## Reference

- Trajectory + design context: `~/GitHub/data-context-builder/documents/knowledge-os/trajectories/newsletter-assistant.md`
- OS-wide framing: `~/GitHub/data-context-builder/documents/knowledge-os/framing.md`
- DBML schemas (for any category that reads `sessions.db` / `raw_store.db`): `docs/schema/*.dbml`
