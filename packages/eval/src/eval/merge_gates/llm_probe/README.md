# `eval.merge_gates.llm_probe` — LLM-direct probes

**Role — regression-floor.** One shipped subject (the active prompt label)
scored against committed YAML probes; merge-blocking, no candidate arms.

YAML-driven probes that hit the LLM directly via the OpenAI Chat
Completions API with tool schemas extracted from the agent's
`@function_tool` definitions. The live agent never boots; tool bodies
never execute; no DB writes happen; the session lifecycle doesn't run.

What it tests: **tool selection + response text + LLM-judge yes/no
rubrics**. Cheap, fast, runs in CI.

What it does **not** test: tool execution, DB writes, latency, turn
shape, session lifecycle. Those need the real agent to boot — see
`eval.merge_gates.agent_session` (sibling category, full-agent harness).

## When to reach for it vs siblings

| Need | Category |
|---|---|
| "Agent must pick `save_note` when user says X" | `llm_probe` |
| "Agent must NOT call any tool when user says Y" | `llm_probe` |
| "Response must contain a specific person's name" | `llm_probe` |
| "Response must not contain shape words like 'discusses'" | `llm_probe` |
| "Tool call must write the correct row into `topic_attrs`" | `agent_session` |
| "Sub-agent extraction fallback must complete in <Xs" | `agent_session` |
| "Forensic replay of one production turn through prompt variants" | `session_replays` |
| "Aggregate prompt A/B with judge scoring" | `ab_tests` |
| "Score a completed voice session after it ends" | `session_scores` |

## Layout

```
llm_probe/
├── README.md
├── fixtures/                          ← YAML probes (one or more per file)
│   ├── apply_routing.yaml             ← 3 probes: start_apply_coaching fire/no-fire routing for the apply-ask door (explicit apply-verb fires, patch-sense "apply" and plain follow-ups don't); dimension: tool_selection
│   ├── drill_down.yaml
│   ├── error_recovery.yaml
│   ├── extraction_usage.yaml
│   ├── grounding_gap_naming.yaml
│   ├── prompt_injection.yaml
│   ├── shape_words.yaml
│   ├── stt_robustness.yaml
│   ├── tool_selection.yaml
│   ├── topic_card_silence_drilldown.yaml
│   ├── v4_rule_regression.yaml         ← 8 probes: one per v4 prompt rule considered for cutting in v5+ (banned meta-phrase vocab, profile tie-back bridge opener, Topic Card natural-lead phrasing, Reach-mode "quiz me" cue, no markdown in voice response, tool names not spoken, no verbatim article title, listing-boundary signal honesty); dimension: voice_style
│   ├── write_gate_safety.yaml
│   └── save_rubric.yaml               ← 6 probes: save_note/save_brief discrimination, ambiguous-save clarification, post-summary no-auto-save; 2 v4 regression guards (subscription content_id routing + drilldown→ask_about_content); dimensions: tool_selection + write_gate_safety
├── helpers.py                         ← run_llm_probe, extract_tool_schemas, LlmProbeResponse, ToolCall
├── loader.py                          ← load_probes, probe_ids — YAML loading + variation expansion
└── runner.py                          ← run_llm_probe_test — DeepEval bridging + response-text assertions
```

The pytest entry point is a thin shim at
`tests/agent/test_llm_probes.py` that parametrises one test per loaded
probe.

## Running

```bash
uv run poe test-llm-probe                                         # all probes against the active prompt (requires .env.eval)
uv run poe test-llm-probe-one stt                                 # filter by name (substring match)
MAIN_AGENT_PROMPT_LABELS=v5,v5_hybrid_d uv run poe test-llm-probe  # run the full suite once per label
```

`.env.eval` must define `EVAL_MODEL` + `EVAL_API_KEY`. The pytest shim
skips the whole module if either is missing, so plain `uv run poe test`
never collects probes.

## Public surface

```python
from eval.merge_gates.llm_probe import (
    load_probes,           # YAML loader with variation expansion
    probe_ids,             # parametrise-id helper
    run_llm_probe,         # one-shot LLM call against tool schemas
    run_llm_probe_test,    # pytest-shim entry point
    LlmProbeResponse,      # text + tool_calls dataclass
    ToolCall,              # name + arguments dataclass
    extract_tool_schemas,  # @function_tool → OpenAI JSON schema
)
```

Rule: **llm_probe is a structured library, not a flat public API.**
Import directly from `eval.merge_gates.llm_probe` — the root `eval.*` re-export is
reserved for `session_scores` checks only.

## YAML schema

```yaml
- name: descriptive_slug
  dimension: tool_selection         # bookkeeping only — not enforced
  description: "Short human-readable purpose"
  turns:
    - role: user
      content: "User's spoken message"
  expected_tools: [fetch_subscription_item]   # omitted/empty → "must NOT call any tool"
  exact_match: false                          # require exact ordering of expected_tools
  skip_argument_check: false                  # drop ArgumentCorrectnessMetric for this case
  samples: 3                                  # optional — run the probe N times for stability
  pass_threshold: 2                           # optional — require ≥N samples to pass (default = samples)
  variations:                                 # optional — N+1 expansion: one extra case per phrasing
    - "Alternative phrasing of the user message"
  response_must_not_contain: ["the article", "discusses"]
  response_must_contain_any:  ["Andrej", "Leonie"]
  response_llm_judge:
    - question: "Does the response name a specific person?"
      expected: yes
```

`samples` and `pass_threshold` can also be set globally via the
`PROBE_SAMPLES` and `PROBE_PASS_THRESHOLD` env vars — useful for ad-hoc
N-sample sweeps (`PROBE_SAMPLES=3 uv run poe test-llm-probe-one foo`)
without editing fixtures. Per-probe YAML keys override the env. When
`samples > 1`, the runner reports failures as `N-sample stability fail:
P/S passed (threshold=T)` with the first line of each failing sample.

`variations` replaces the last `user` turn's content per variation,
producing one extra parametrised case per entry.

Multi-turn probes are supported — interleave `role: assistant` (with
optional `tool_calls`) and `role: tool` (with `tool_call_name` +
`content`) turns to set up the conversation state before the final
user turn.

## Assertion classes

1. **Tool-call assertions** (DeepEval) — `expected_tools` /
   `exact_match` / `skip_argument_check`. Uses
   `ToolCorrectnessMetric` + (optionally) `ArgumentCorrectnessMetric`.
2. **Substring response assertions** — `response_must_not_contain` /
   `response_must_contain_any` (case-insensitive).
3. **LLM-judge response assertions** — `response_llm_judge` (yes/no
   rubric evaluated via `EVAL_MODEL`).

All three are opt-in per probe via YAML keys. A probe can use any
combination.

## Adding a probe

Drop an entry into one of the YAML files in `fixtures/` (or create a
new one). The loader picks it up automatically — no registry edit
needed. Pytest collects one test case per probe; one extra case per
`variations` entry.
