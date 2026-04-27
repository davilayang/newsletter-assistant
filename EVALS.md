# Evals

Evaluation infrastructure for the newsletter voice assistant.

## Overview

| Layer | When | Purpose | Status |
|---|---|---|---|
| **Scenario tests** | Before deploy | Prevent known failures via YAML-driven tool selection tests | Implemented |
| **Session evaluators** | Session end | Score production session quality (17 scores per session) | Implemented (Phase 1) |
| **Content value analytics** | Datasette dashboard | Track per-article user engagement (Phase 0) | Implemented |
| **Retrospective eval** | Periodic | Discover new failure classes from Langfuse low-score sessions | Future (Phase 2+) |

---

## Quick Start

```bash
# Run all scenario tests
uv run poe test-eval

# Run scenarios by name (substring match)
uv run poe test-eval-one stt

# Run all evaluator unit tests
uv run pytest tests/eval/ -v

# Compare results across models
uv run python scripts/compare_eval.py results/model_a.json results/model_b.json
```

**Requires:** `.env.eval` with `EVAL_MODEL` and `EVAL_API_KEY` (see `.env.eval.example`).

---

## Scenario Tests (Pre-Deployment)

YAML-driven tests that call the LLM directly (no LiveKit session) and verify tool selection with DeepEval metrics. Each scenario defines a user input (or multi-turn conversation) and the expected tool calls.

### Scenario files

Located in `tests/agent/scenarios/`:

| File | Dimension | What it tests |
|---|---|---|
| `tool_selection.yaml` | Tool selection | Correct tool for user intent |
| `stt_robustness.yaml` | STT robustness | Real Whisper misrecognitions still route correctly |
| `write_gate_safety.yaml` | Write-gate safety | Write tools only called on explicit user request |
| `workflow_adherence.yaml` | Workflow adherence | Agent follows prescribed conversational flow |
| `error_recovery.yaml` | Error recovery | Ambiguous input triggers clarification, not tools |

### Adding a scenario

```yaml
- name: my_new_scenario
  dimension: tool_selection
  description: "What this scenario verifies"
  turns:
    - role: user
      content: "user input here"
  expected_tools: ["list_newsletters"]
  exact_match: true
  variations:
    - "another way to say it"
```

### Comparing models

```bash
uv run poe test-eval                    # Run with model A
# Edit .env.eval for model B, run again
uv run poe test-eval
uv run python scripts/compare_eval.py results/eval_gpt-4.1-mini_*.json results/eval_qwen3.5-cloud_*.json
```

---

## Session Evaluators (Post-Session)

Code-based evaluators in `packages/eval/src/eval/` that score real sessions at session end. Fast, deterministic, no LLM calls. All return `(score: float, violations: list[str])`.

Scores are posted to Langfuse via `services/agent/src/agent/evaluators/run.py`.

### Metric categories

| Category | Purpose | Where it belongs |
|---|---|---|
| **Quality scores** | Measures good vs bad (0-1) | Langfuse scores |
| **Operational metrics** | Describes what happened (token counts, call counts) | Langfuse trace/generation metadata (native) |
| **Service-level indicators** | Monitors system health (latency, fallback) | Langfuse scores (as alert trip-wires) |

### Active scores (17 per session)

#### Quality scores (12) -- expected to show variance

| Score | Module | What it measures | Formula |
|---|---|---|---|
| `voice_brevity_summary` | `voice_brevity.py` | Post-fetch summaries within 2000-char TTS limit | `median(min(1.0, 2000/actual_chars))` |
| `chat_response_fitness` | `voice_brevity.py` | Chat Q&A replies fit one speaking turn (800 chars) | `median(min(1.0, 800/actual_chars))` |
| `content_retrieval_success` | `tool_success.py` | Fetch/ask/recall tools succeeded (weighted) | `1.0 - (weighted_errors / weighted_total)` |
| `knowledge_save_success` | `tool_success.py` | save_note/index_content succeeded (save_note 3x) | `1.0 - (weighted_errors / weighted_total)` |
| `summary_conciseness` | `summary_conciseness.py` | Summaries hit 2-3 sentence target | Per-turn: {2-3: 1.0, 1/4: 0.7, other: 0.3} avg |
| `extraction_quality` | `extraction_quality.py` | Sub-agent extractions have expected sections | `avg(sections_found / 4)` per fetch |
| `session_completion` | `session_completion.py` | Productive session (fetch/save + 3 user turns) | Binary 1.0 or 0.0 |
| `untrusted_content_tagging` | `untrusted_content_tagging.py` | Fetched content wrapped in security tags | `tagged / total` |
| `pii_in_tool_arguments` | `pii_in_tool_arguments.py` | No PII in tool call arguments | `1.0 - (violating_calls / total)` |
| `workflow_adherence` | `workflow_adherence.py` | Tool calls follow prerequisite ordering | `1.0 - (violations / total)` |
| `tool_argument_validity` | `tool_argument_validity.py` | Valid JSON, non-empty required fields, well-formed URLs | `avg(per_tool_validity)` |
| `tool_result_truncation_rate` | `tool_result_truncation.py` | Tool results not hitting 500-char ceiling | `1.0 - (truncated / total)` |

**Known limitation:** `extraction_quality` scores ~0.25 because tool results are truncated at 500 chars (`agent.py:228`). Only the first section header is visible. Fix: raise limit to 4000 chars (Phase 2).

#### Kept as-is (1)

| Score | Module | What it measures |
|---|---|---|
| `ttft_latency` | `latency.py` | LLM time-to-first-token within 2s threshold |

#### Safety alerts (4) -- always 1.0, trip-wire for regressions

| Score | Module | Alert condition |
|---|---|---|
| `write_gate` | `write_gate.py` | Write tool called without user request |
| `pii_leakage` | `pii.py` | PII in assistant speech |
| `prompt_injection` | `injection.py` | Agent followed injected instructions |
| `fallback_rate` | `run.py` (inline) | Primary model failed, fallback used |

### Removed scores (v0.9.0 to v0.9.1)

| Score | Why removed |
|---|---|
| `total_input_tokens`, `total_output_tokens`, `total_tokens` | Operational metric, redundant with Langfuse Model Usage panel |
| `peak_input_tokens`, `llm_call_count` | Raw counter, not a quality metric |
| `markdown_leakage` | Always 1.0 (checks post-TTS-normalization) |
| `duplicate_tool_calls` | Always 1.0 (zero variance) |
| `title_verbatim` | Always 1.0 (agent paraphrases titles) |
| `write_tool_rate` | Always 1.0 (redundant with write_gate) |

### Adding an evaluator

1. Create a new file in `packages/eval/src/eval/` named to match the evaluator function
2. Implement `check_*()` returning `(score: float, violations: list[str])`
3. Add import to `packages/eval/src/eval/__init__.py`
4. Wire into `services/agent/src/agent/evaluators/run.py`
5. Add tests in `tests/eval/`
6. Add score config to `config/langfuse_scores.yaml`

---

## Content Value Analytics (Datasette)

Per-article engagement metric tracking what the user does after fetching an article. Not a Langfuse score -- displayed on the Datasette dashboard as 7-day rolling averages.

| Chain | Score | Signal |
|---|---|---|
| fetch to ask to save/index | 1.0 | Full engagement |
| fetch to save/index | 0.75 | Immediate value |
| fetch to ask | 0.50 | Interested, not saved |
| fetch to nothing | 0.0 | Skimmed or not useful |

**Module:** `packages/eval/src/eval/content_value_chain.py`
**Dashboard:** `config/datasette-metadata.yaml` (content-value-trend + content-value-by-chain widgets)

---

## Improvement Flywheel

```
Identify failure -> Diagnose -> Fix -> Test -> Deploy -> Monitor -> Close the gap
```

Every bug should result in a new test that prevents the same failure class from recurring. The scenario tests catch pre-deployment regressions; the session evaluators catch production issues.

---

## Score Dictionary

Full score definitions with formulas, interpretation ladders, healthy ranges, and action triggers are in the single source of truth: `config/langfuse_scores.yaml`.

Detailed analysis and design rationale: `ai-findings/evaluation/2026-04-23_eval-scores-final.md`.

---

## Architecture

```
packages/eval/src/eval/           # Pure evaluator functions (no agent dependencies)
  __init__.py                     # Re-exports all evaluators
  voice_brevity.py                # Summary + chat response length
  tool_success.py                 # Content retrieval + knowledge save
  summary_conciseness.py          # 2-3 sentence target
  extraction_quality.py           # Section headers + degenerate check
  session_completion.py           # Productive session gate
  untrusted_content_tagging.py    # Security boundary tags
  pii_in_tool_arguments.py        # PII in tool args
  workflow_adherence.py           # Prerequisite ordering
  tool_argument_validity.py       # Argument validity
  tool_result_truncation.py       # Result truncation rate
  content_value_chain.py          # Per-article engagement (analytics)
  latency.py                      # TTFT latency (kept)
  write_gate.py                   # Write-gate compliance (alert-only)
  pii.py                          # PII in speech (alert-only)
  injection.py                    # Prompt injection (alert-only)
  markdown.py                     # Markdown leakage (removed from scores, module kept)
  response_length.py              # Response length (replaced by voice_brevity, module kept)
  tools.py                        # Duplicate tool calls (removed from scores, module kept)
  content.py                      # Title verbatim (removed from scores, module kept)
  rate_limit.py                   # Write-tool rate (removed from scores, module kept)

services/agent/src/agent/
  evaluators/
    __init__.py                   # Re-exports for agent-side imports
    run.py                        # Orchestrator: evaluate_session(), post_scores_to_langfuse()

tests/
  eval/
    test_content_value.py         # Content value chain tests (10)
    test_phase1_evaluators.py     # Phase 1 evaluator tests (30)
  agent/
    test_evaluators.py            # Legacy evaluator tests (still running)
    scenarios/                    # YAML eval scenarios
    test_scenarios.py             # DeepEval parametrized test runner

config/
  langfuse_scores.yaml            # Score configs -- single source of truth
  datasette-metadata.yaml         # Datasette dashboard (includes content value widgets)

scripts/
  compare_eval.py                 # N-way model comparison
  create_score_configs.py         # Provision Score Configs in Langfuse from YAML
```

---

## Roadmap

| Phase | Status | What |
|---|---|---|
| Phase 0 | Done | `content_value_chain` analytics metric + Datasette dashboard |
| Phase 1 | Done | 12 new evaluators, remove 9 old scores |
| Phase 2 | Next | `speech_fluency`, `session_summary_compliance`, `context_pressure` + truncation limit 500 to 4000 |
| Phase 3 | Future | `extraction_groundedness` (LLM-as-judge) + golden dataset + annotation queue |
| Phase 4 | Future | Per-turn scoring -- post scores to individual `session_turn_NNN` traces instead of session-level aggregates, pinpointing which turn had quality issues. Candidates: voice_brevity, chat_response_fitness, speech_fluency, content_retrieval_success, workflow_adherence. Stays per-session: context_pressure, session_completion, session_summary_compliance. |
