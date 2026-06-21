# `eval.agent_session` — full-agent harness fixtures

YAML-driven fixtures that drive the agent through a fixed sequence of
turns, dispatch tool calls through a mock-tool dispatcher at the
fetcher boundary, write to a tmp `sessions.db` / `raw_store.db`, and
assert on DB rows + tool argument shape + tool result content.

What it tests: **DB writes + tool arg shape + turn shape + session
lifecycle**. Sibling to `llm_probe` (LLM-direct, no DB writes); the two
together cover the pre-merge gate.

Two modes (per fixture, set via top-level `mode:` key):

- **`mode: replay`** (default) — the YAML authors every turn including
  the assistant's `tool_calls`. The runner replays them in order
  against the mock dispatcher. Fully offline; runs in CI without an
  API key.
- **`mode: llm`** — assistant `tool_calls` produced by `EVAL_MODEL`
  (typically `gpt-4.1-mini`) against the production tool schemas. Per
  hop the runner records an `llm_events` row in the tmp `sessions.db`
  so `latency.ttft_p90_under_ms` + `resilience.fallback_handled_gracefully`
  fire on real data. Skipped when `EVAL_MODEL` / `EVAL_API_KEY` are
  missing.

Both modes share the same mock-tool dispatcher, DB write paths,
assertion engine, and `_inverse_` convention.

## When to reach for it vs siblings

| Need | Category |
|---|---|
| "Tool call must write the correct row into `topic_attrs`" | `agent_session` |
| "Tool result must be non-empty after this fetch" | `agent_session` |
| "Tool arg `bypass_truncation` must be a real bool, not the string `'true'`" | `agent_session` |
| "Agent must pick `save_note` when user says X" | `llm_probe` |
| "Response must contain a specific person's name" | `llm_probe` |
| "Forensic replay of one production turn through prompt variants" | `replay` |
| "Aggregate prompt A/B with judge scoring" | `benchmark` |
| "Score a completed voice session after it ends" | `post_session` |

## Layout

```
agent_session/
├── README.md
├── fixtures/                          ← YAML fixtures
│   ├── healthy_kp_queue.yaml          PR C
│   ├── multi_turn_ask_placeholder.yaml PR D-1 — turn_shape + grounding green path
│   ├── stt_garble_subscription_miss.yaml PR D-2 — LLM-mode positive
│   ├── extraction_fallback.yaml       PR D-3 — sub-agent fallback completes
│   ├── truncation_clean_retry.yaml    PR D-3 — truncation + bypass_truncation retry
│   ├── profile_update_intent.yaml     PR D-3 — synthesized; update_profile dispatch
│   ├── _inverse_empty_tool_result.yaml         PR C — content
│   ├── _inverse_orphan_placeholder.yaml        PR D-1 — turn_shape
│   ├── _inverse_degenerate_response.yaml       PR D-1 — grounding (#4)
│   ├── _inverse_string_boolean_double_fetch.yaml PR D-1 — resilience.tool_retry_count
│   ├── _inverse_mock_tool_edge_case.yaml       PR D-2 — empty mock result
│   ├── _inverse_crash_with_stt_garbles.yaml    PR D-3 — crash (#3) + STT garble (#7)
│   └── _inverse_truncation_then_crash.yaml     PR D-3 — clean retry then crash (#3)
├── assertions/
│   ├── __init__.py                    AssertionResult re-export
│   ├── _result.py                     AssertionResult dataclass
│   ├── content.py                     CapturedToolCall, check_tool_result_non_empty
│   ├── db_writes.py                   check_ended_at_populated, check_topic_attrs_populated_for_content
│   ├── tool_arg_shape.py              check_forbid_string_booleans
│   ├── turn_shape.py    PR D          check_no_orphan_placeholder
│   ├── latency.py       PR D          check_ttft_p90_under_ms, check_total_duration_under_ms
│   ├── resilience.py    PR D          check_tool_retry_count, check_fallback_handled_gracefully
│   └── grounding.py     PR D          check_response_cites_sources, check_relevant_to_prior_context
├── isolation.py                       isolated_data_dir — tmp DATA_DIR + fresh DB_PATH bindings per fixture
├── llm_step.py          PR D-part-2   LLMClient protocol + OpenAIClient (production) + LLMStepResponse / LLMToolCall
├── loader.py                          load_fixtures + fixture_ids + resolve_recorded_result contract
├── mock_tools.py                      MockToolDispatcher (subset match + nth ordinal + ambiguous hard-fail)
└── runner.py                          run_fixture + collect_assertions (replay + llm mode dispatch)
```

The pytest entry point is a thin shim at
`tests/agent/test_agent_sessions.py` that parametrises one test per
loaded fixture and treats fixtures whose name starts with `_inverse_`
as "must fail at least one assertion."

## Running

```bash
uv run poe test-agent-session                                       # all fixtures
uv run poe test-agent-session-one healthy_kp_queue                  # one by name (substring match)
```

Replay-mode fixtures run fully offline — no API key needed. LLM-mode
fixtures (top-level `mode: llm`) consume `EVAL_MODEL` + `EVAL_API_KEY`
from `.env.eval` (same pattern as `llm_probe`). The pytest shim skips
LLM-mode fixtures individually when those env vars are missing — replay
fixtures stay offline forever.

## Public surface

```python
from eval.agent_session.loader import load_fixtures, fixture_ids, resolve_recorded_result
from eval.agent_session.runner import run_fixture, collect_assertions, RunResult
from eval.agent_session.isolation import isolated_data_dir, IsolatedPaths
from eval.agent_session.mock_tools import (
    MockToolDispatcher, MockRule, NoMockMatch, AmbiguousMockMatch, rules_from_yaml,
)
from eval.agent_session.assertions import AssertionResult
from eval.agent_session.assertions.content import CapturedToolCall, check_tool_result_non_empty
from eval.agent_session.assertions.tool_arg_shape import check_forbid_string_booleans
from eval.agent_session.assertions.db_writes import (
    check_ended_at_populated, check_topic_attrs_populated_for_content,
)
```

Rule: **agent_session is a structured library, not a flat public API.**
Import directly from the relevant submodule; the root `eval.*` re-export
is reserved for `post_session` checks only.

## YAML schema

PR C schema (replay mode) is a superset of `llm_probe`. New keys are
opt-in:

```yaml
- name: healthy_kp_queue
  description: "Healthy kp_queue fetch — three assertion classes pass."

  turns:
    - role: user
      content: "Fetch the latest item from my knowledge pipeline queue."
    - role: assistant
      tool_calls:
        - name: fetch_subscription_item
          arguments: '{"source": "kp_queue", "bypass_truncation": true}'
    - role: tool
      tool_call_name: fetch_subscription_item

  # Inline-literal canned results (subset match + nth ordinal).
  mock_tools:
    fetch_subscription_item:
      - match: {source: kp_queue}
        result: "# Markdown content..."

  # Tool-argument shape assertions
  tool_argument_shape:
    fetch_subscription_item:
      forbid_string_booleans: [bypass_truncation]

  # Session-level assertions
  session_assert:
    ended_at_populated: true

  # DB-write assertions (PR C wires topic_attrs_populated_for_content;
  # PR D expands the set)
  db_assert:
    topic_attrs_populated_for_content: "kp_queue::abc123"

  # PR D — turn-shape assertions (over assistant turn texts)
  turn_shape:
    no_orphan_placeholder: true

  # PR D — latency assertions (over llm_events.ttft_ms + session
  # started_at/ended_at delta; replay-mode fixtures noop-pass since
  # no llm_events fire — LLM-driven mode will populate them)
  session_assert:
    ttft_p90_under_ms: 8000
    total_duration_under_ms: 60000

  # PR D — resilience assertions
  resilience:
    tool_retry_count:
      fetch_subscription_item: {min: 0, max: 1}
    fallback_handled_gracefully: true

  # PR D-3 — top-level toggle. When true, the runner skips
  # session_store.end_session(), leaving sessions.ended_at NULL — used
  # by inverse fixtures that exercise failure mode #3 (crash). Default
  # false.
  simulate_crash: true

  # PR D — grounding assertions (substring-based; the topic_attrs lookup
  # variant lands in PR E)
  grounding:
    response_cites_sources:
      expected_phrases: ["LSH attention", "block-wise hashing"]
      min_hits: 1
    relevant_to_prior_context:
      topic_keywords: ["named concepts"]
```

## Mock-tool matching semantics

1. **Subset matching.** A `match:` block's keys + values must be a
   subset of the decoded `arguments` dict. Missing keys = "don't care".
   Values compared as decoded JSON, not strings.
2. **`nth` ordinal.** Default `1`. Repeated calls to the same tool with
   matching args walk through `nth=1, 2, 3, ...` in order.
3. **Ambiguous match.** Two rules with the same tool name, overlapping
   matches, and identical effective `nth` = hard fail
   (`AmbiguousMockMatch`).
4. **No match.** Hard fail (`NoMockMatch`). The runner currently
   degrades to an empty result string — the next `tool_result_non_empty`
   assertion will catch the regression deterministically.

JSONPath / callable matchers are deferred until subset matching hits a
real wall in PR D / E fixtures.

## `from_session:` recorded results

Wired in PR E. The dispatcher reads `core_llm_calls.output` from the
production `sessions.db` and returns it as the canned mock result —
free fidelity, zero invention.

```yaml
mock_tools:
  ask_about_content:
    - match: {content_id: kp_queue::abc}
      from_session: newsletter-ca727293d60c   # local sessions.db
      turn_ordinal: 3                          # 1-based N-th call to this caller
```

Scope is **sub-agent calls only** — anything routed through
`core.llm.invoke._emit_telemetry`'s chokepoint into `core_llm_calls`
(`extract_content`, `ask_about_content`, `profile_processor`,
`summarize`, MCP extraction-cache). Voice-loop tool result lookup from
`tool_calls` is out of scope; use inline-literal `result:` for those.

The dispatcher takes a `recorded_result_resolver` callable at
construction (`runner.run_fixture` wires the production
`knowledge._db.DB_PATH` it captures *before* `isolated_data_dir` swaps
to the tmp DB). Calling `dispatch()` on a rule with `from_session` set
but no resolver wired raises `RuntimeError` — the seam is explicit, not
silent.

**Skip-when-missing.** The pytest shim skips fixtures whose
`from_session: <id>` references a session not present in the local
`sessions.db` (the shim catches `ValueError` from
`resolve_recorded_result`). CI never breaks on a portable repo; local
runs that have the recorded session get real fidelity.

## Adding a fixture

Drop an entry into a YAML file under `fixtures/` (or create a new one).
The loader picks it up automatically. Fixture name conventions:

- **Regular fixtures** — must pass every assertion the YAML opts into.
- **`_inverse_` prefix** — must FAIL at least one assertion. Used to
  prove the harness catches regressions through the fixture path, not
  just unit-test mocks.

## Sharing a fixture with `llm_probe`

When a fixture probes the same prompt variant in both categories (e.g.
tool-selection check + DB-write check on the same turn shape), avoid
YAML duplication via symlink:

```bash
ln -s ../../llm_probe/fixtures/foo.yaml agent_session/fixtures/foo.yaml
```

Sharable fixtures stay co-located with their primary owner. The
agent_session-only YAML keys (`mock_tools`, `tool_argument_shape`,
`db_assert`, `session_assert`) are ignored by `llm_probe`'s loader; the
`llm_probe`-only keys (`expected_tools`, `response_must_not_contain`,
…) are ignored by this loader.
