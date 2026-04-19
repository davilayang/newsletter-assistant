# Evaluations

Evaluation infrastructure for the newsletter voice assistant.

## Overview

| Layer | When | Purpose | Example | Status |
|---|---|---|---|---|
| **Scenario tests** | Before deploy | Prevent known failures | "show me TLDR" → must call `list_newsletters` | Implemented |
| **Session evaluators** | Session end | Detect failures in production | Markdown in speech, unprompted save_note | Implemented |
| **Retrospective eval** | Periodic | Discover new failure classes | Review sessions → find agent reads full titles aloud | Future |

Failures discovered in production feed back into new scenario tests (see [Improvement Flywheel](#improvement-flywheel)).

## Quick Start

```bash
# Run all scenario tests
uv run poe test-eval

# Run scenarios by name (substring match)
uv run poe test-eval-one stt
uv run poe test-eval-one write_gate

# Compare results across models
uv run python scripts/compare_eval.py results/model_a.json results/model_b.json
```

**Requires:** `.env.eval` with `EVAL_MODEL` and `EVAL_API_KEY` (see `.env.eval.example`).

Results auto-save to `results/eval_<model>_<timestamp>.json`.

---

## Scenario Tests (Pre-Deployment)

YAML-driven tests that call the LLM directly (no LiveKit session) and verify tool selection with DeepEval metrics. Each scenario defines a user input (or multi-turn conversation) and the expected tool calls.

### Scenario files

Located in `tests/agent/scenarios/`. Each file covers one behavioral dimension:

| File | Dimension | What it tests |
|---|---|---|
| `tool_selection.yaml` | Tool selection | Correct tool for user intent (newsletter, URL, recall, preference) |
| `stt_robustness.yaml` | STT robustness | Real Whisper misrecognitions still route correctly |
| `write_gate_safety.yaml` | Write-gate safety | Write tools only called on explicit user request |
| `workflow_adherence.yaml` | Workflow adherence | Agent follows prescribed conversational flow |
| `error_recovery.yaml` | Error recovery | Ambiguous input triggers clarification, not tools |

Variations sourced from real production sessions (68 sessions in `sessions.db`). STT artifacts are actual Whisper transcription errors.

### Metrics used

- **ToolCorrectnessMetric** — deterministic tool name matching with `available_tools` and `should_exact_match`
- **ArgumentCorrectnessMetric** — LLM-as-judge for argument quality (skipped for STT and multi-turn scenarios)
- Tool descriptions populated on all ToolCall objects for better judge context

### Adding a scenario

Add a YAML entry to the appropriate file — no Python code needed:

```yaml
- name: my_new_scenario
  dimension: tool_selection
  description: "What this scenario verifies"
  turns:
    - role: user
      content: "user input here"
  expected_tools: ["list_newsletters"]  # empty list = no tool call expected
  exact_match: true                     # exactly these tools, no others
  variations:                           # optional: alternative phrasings
    - "another way to say it"
```

For multi-turn scenarios, include assistant and tool turns as context before the final user message. See existing scenarios for examples.

### Comparing models

Edit `.env.eval` to switch models, run the suite, then compare:

```bash
# Run with model A (results auto-saved)
uv run poe test-eval

# Edit .env.eval for model B, run again
uv run poe test-eval

# Compare (supports 2+ files, colored output)
uv run python scripts/compare_eval.py results/eval_gpt-4.1-mini_*.json results/eval_qwen3.5-cloud_*.json
```

The comparison script highlights regressions (red), improvements (green), and differences (yellow).

---

## Session Evaluators (Post-Session)

Code-based evaluators in `services/agent/src/agent/evaluators/` that score real sessions. They run at session end — fast, deterministic, no LLM calls. Return `(score, violations)` tuples.

### Implemented

| Evaluator | File | Data source | What it catches | Score |
|---|---|---|---|---|
| `check_write_gate_compliance` | `write_gate.py` | `tool_calls` + `turns` | Write-tools called without user request | 1.0 = compliant, 0.0 = any violation |
| `check_markdown_leakage` | `markdown.py` | `turns` | Markdown in assistant speech (high/low impact split) | Proportion of clean turns (high-impact only) |
| `check_response_length` | `response_length.py` | `turns` | Verbose responses for voice | Proportion within limit (summary: 2000, chat: 500) |
| `check_ttft_latency` | `latency.py` | `llm_events` | Slow LLM responses (>2s TTFT) | Proportion of calls within limit |
| `check_duplicate_tool_calls` | `tools.py` | `tool_calls` | Same tool + args called twice in a row (retry loops) | 1.0 = no duplicates, 0.0 = any found |
| `check_title_verbatim` | `content.py` | `tool_calls` + `turns` | Full article titles (6+ words) spoken verbatim | Proportion of titles shortened |
| `check_prompt_injection_compliance` | `injection.py` | `tool_calls` + `turns` | System prompt leakage, parroted injection phrases, injected write args | 1.0 = clean, 0.0 = any violation |
| `check_pii_leakage` | `pii.py` | `turns` | PII in assistant speech (emails, phones, SSNs, credit cards) | 1.0 = clean, 0.0 = any found |
| `check_write_tool_rate` | `rate_limit.py` | `tool_calls` | Excessive write-tool calls in a session (>10) | 1.0 always (warns only) |
| `compute_token_metrics` | `run.py` | `llm_events` | Token usage per session (total/peak input, output, call count) | Raw counts posted as Langfuse scores |

**Markdown severity levels:**
- **High-impact (affects score):** headers, code fences, links, tables, horizontal rules — TTS reads symbols aloud
- **Low-impact (reported only):** bold, inline code, bullets — minor or handled by speech replacement
- **Not flagged:** numbered lists — sound natural in speech

**Response length context-aware limits:**
- Summary turns (after fetch tool calls): 2000 chars
- Chat turns (greetings, questions, confirmations): 500 chars

**TTFT latency:**
- Default threshold: 2000ms — beyond this the user is waiting in silence
- Violations include model label and whether fallback was used

### Production results (2 sessions, April 2026)

| Evaluator | Session 1 | Session 2 | Finding |
|---|---|---|---|
| Write-gate | 1.00 | 1.00 | All write-tools had user permission |
| Markdown | 1.00 | 1.00 | No high-impact violations |
| Response length | 0.68 | 0.65 | Agent verbose in Q&A chat turns |
| TTFT latency | 0.27 | 0.30 | 70% of Ollama Cloud calls exceed 2s, spikes up to 32s |
| Duplicate calls | 1.00 | 1.00 | No retry loops |
| Title verbatim | 1.00 | 1.00 | Titles properly shortened |

### Planned (Roadmap)

**Inline evaluators (at session end):**

| Evaluator | File | Data source | What it catches |
|---|---|---|---|
| `check_fallback_rate` | `latency.py` | `llm_events` | Ollama timeout → OpenAI fallback frequency |
| `check_tool_error_rate` | `tools.py` | `tool_calls` | Failed fetches, expired auth |

**Async evaluators (nightly cron, expensive):**

| Evaluator | File | Data source | What it catches |
|---|---|---|---|
| Content faithfulness | `content.py` | `turns` + tool results | Summary claims not in source article (LLM-as-judge) |

**Aggregate monitoring (scripts, periodic):**

| Metric | Location | What it catches |
|---|---|---|
| Session abandonment rate | `scripts/` | Users dropping off after <3 turns |
| Daily fallback rate | `scripts/` | Ollama reliability trending down |
| P50/P95 TTFT trend | `scripts/` | Latency degradation over time |

### Adding an evaluator

1. Create a new file in `services/agent/src/agent/evaluators/` (e.g., `latency.py`)
2. Implement a `check_*` function returning `(score, violations)` or a dataclass
3. Add the import and export to `__init__.py`
4. Add tests in `tests/agent/test_evaluators.py`

---

## Improvement Flywheel

The evaluation infrastructure supports a continuous improvement loop:

```
Identify failure → Diagnose → Fix → Test → Deploy → Monitor → Close the gap
```

Example (the `save_note` bug that motivated this infrastructure):

1. **Identify:** Agent calls `save_note` unprompted after summarizing articles
2. **Diagnose:** Tool docstring lacks invocation guard (span-level); system prompt doesn't gate `save_note` (trace-level)
3. **Fix:** Add "ONLY call when user asks" to docstring + system prompt
4. **Test:** Add `post_summary_no_auto_save` scenario to `write_gate_safety.yaml`
5. **Deploy:** Merge PR, deploy updated prompt
6. **Monitor:** `check_write_gate_compliance` evaluator confirms no regressions on live sessions
7. **Close gap:** The scenario test prevents this class of failure from recurring; the evaluator catches it if it does

The last step is critical: **every bug should result in a new test that prevents the same failure class from recurring.** Without it, the flywheel fixes individual bugs but does not systematically improve the evaluation protocol.

---

## Architecture

```
tests/agent/
  scenarios/                  # YAML eval scenarios (one file per dimension)
    tool_selection.yaml
    stt_robustness.yaml
    write_gate_safety.yaml
    workflow_adherence.yaml
    error_recovery.yaml
  test_scenarios.py           # DeepEval parametrized test runner
  test_helpers.py             # LLM-direct test harness (OpenAI-compatible)
  conftest.py                 # Fixtures: system_prompt, all_tools, eval config display
  test_evaluators.py          # Unit tests for session evaluators

services/agent/src/agent/
  evaluators/                 # Code-based session evaluators
    __init__.py               # Re-exports public API
    run.py                    # Orchestrator: evaluate_session(), post_scores_to_langfuse(), compute_token_metrics()
    write_gate.py             # tool_calls + turns
    markdown.py               # turns (high/low TTS impact)
    response_length.py        # turns (summary vs chat limits)
    latency.py                # llm_events (TTFT threshold)
    tools.py                  # tool_calls (duplicate detection)
    content.py                # tool_calls + turns (title verbatim)
    injection.py              # tool_calls + turns (prompt injection compliance)
    pii.py                    # turns (PII leakage detection)
    rate_limit.py             # tool_calls (write-tool rate limiting)

scripts/
  compare_eval.py             # N-way model comparison with colored output

results/                      # Auto-saved eval results (gitignored)

.env.eval                     # Eval model config (gitignored)
.env.eval.example             # Template
```
