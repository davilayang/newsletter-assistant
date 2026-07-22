# `eval.merge_gates.agent_session` — full-agent harness fixtures

**Role — regression-floor.** One shipped subject (the full agent) scored
against committed YAML fixtures; merge-blocking, no candidate arms.

YAML-driven fixtures that drive the agent through a fixed sequence of
turns, dispatch tool calls through a mock-tool dispatcher at the
fetcher boundary, write to a tmp `sessions.db` / `corpus.db`, and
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

### When to use which mode

| Question | Use mode |
|---|---|
| "Does the assertion engine catch this bug shape?" (harness self-test) | replay |
| "Does this fixture's YAML wiring reach the right check_* function?" (regression-guard against future refactor) | replay |
| "What does a healthy production session look like as turn-shape documentation?" | replay (founding corpus uses this) |
| **"Does the production agent under the current `main_agent` prompt still emit this bug?"** | **llm** |
| **"Did a `main_agent` prompt change fix bug X without regressing bug Y?"** | **llm** |
| "Does a tool-docstring rewrite still route the LLM to the right tool?" | llm |
| "Does the Topic Card structure mislead the LLM into wrong behaviour?" | llm |

Rule of thumb: **replay = scaffolding (harness-correctness); llm =
measurement (production-correctness).** Bug-detection fixtures
shipped today live in llm mode; replay fixtures stay for harness
self-test + production turn-shape documentation.

Bug fixtures are never *both* — pick the load-bearing mode. If a bug
fixture is replay-only, its assertion engine is being tested but the
production agent is not, so the fixture doesn't gate a prompt change.
If a bug fixture is llm-only, the production agent is being measured.
Don't author both versions of the same bug — duplicated effort with no
extra signal.

### LLM-mode confidence ladder for prompt / tool-docstring iteration

LLM-mode signal is real but bounded. Four levels of confidence; today's
harness sits at level 2, with level 4's card injection shipped.

1. **Single-sample LLM run.** What ships today. Catches gross
   regressions ("v5 still emits 'What stuck?' every time"). Stochastic
   misses possible.
2. **Multi-prompt-label sweep.** `MAIN_AGENT_PROMPT_LABELS=v4,v5 uv run
   poe test-agent-session` runs the suite once per label. Compares
   bug-rate at single-sample resolution across labels.
3. **N-sample per fixture.** Not yet wired. Each fixture runs N=5
   times; reports rate per fixture per label. Catches partial
   regressions ("v5 only emits the bug 40% of the time vs v4's 100%").
   One-line extension to the pytest shim.
4. **Per-turn card injection.** Shipped. In `mode: llm`, the runner
   composes a Profile Card system message per user turn (and a Topic
   Card too, but only when `settings.inject_topic_card` is on) via
   production's `core.prompts.assembly.compose_per_turn_messages` — the
   same function production's `inject_per_turn` calls — so a fixture
   opting into `topic_card:` / `profile_card:` YAML blocks sees exactly
   what the live agent sees per turn (Topic before Profile, an empty
   card dict is dropped, both are ephemeral — fed to the LLM, never
   persisted as session turns). The Topic Card is **off by default** —
   production stopped injecting it after a card-ablation eval found the
   system-role card suppresses verified retrieval — so a fixture that
   needs the Topic Card on-path must set `inject_topic_card` (the
   `mode: llm` topic-injection tests do this via `monkeypatch`).
   Recorded source content via
   `from_session:` (borrowing a real production Topic Card by session
   id) is a separate, still-open piece — fixtures today hand-author the
   card dict inline.

**What today's LLM-mode harness CAN tell you:**

- "Bug #X is currently live under prompt label Y" (yes/no, single-sample).
- "Prompt label v5 closes the most-obvious bug-shape variations of bugs
  #A, #B, #C compared to v4" (sweep mode, single-sample per pair).
- "Tool-docstring rewrite Z routed the LLM differently on this fixture"
  (substring assertions, single-sample).
- "Does a thin/misleading Topic Card change the agent's tool-routing
  behaviour on this turn?" (card-injection fixtures, single-sample).

**What today's LLM-mode harness CANNOT tell you:**

- The bug rate (need level 3 N-sample).
- Whether the bug appears under *recorded* production source content
  and card values, as opposed to a hand-authored fixture card (need
  `from_session:` card sourcing — not yet wired for `topic_card:` /
  `profile_card:`).

Practical guidance for shipping a prompt iteration:

- **Sanity-check the iteration** with today's harness — quick yes/no
  signal that the gross bug shape is gone.
- **Before merging to production**, escalate to level 3 (N-sample) so
  the bug rate is measurable, not just the bug presence.
- **For high-stakes shifts** (e.g. main_agent v4 → v5 default flip),
  add `topic_card:` / `profile_card:` blocks to the fixture so the
  harness sees the same per-turn context production injects.

## When to reach for it vs siblings

| Need | Category |
|---|---|
| "Tool call must write the correct row into `topic_attrs`" | `agent_session` |
| "Tool result must be non-empty after this fetch" | `agent_session` |
| "Tool arg `bypass_truncation` must be a real bool, not the string `'true'`" | `agent_session` |
| "Does the agent emit bug-shape X under the current `main_agent` prompt?" | `agent_session` (mode: llm) |
| "Did the v4→v5 prompt iteration fix bug X without regressing Y?" | `agent_session` (mode: llm; sweep `MAIN_AGENT_PROMPT_LABELS`) |
| "Agent must pick `save_note` when user says X" | `llm_probe` |
| "Response must contain a specific person's name" | `llm_probe` |
| "Re-run **one recorded production session** through prompt variants for forensic diagnosis" | `session_replays` |
| "Aggregate prompt A/B with judge scoring" | `ab_tests` |
| "Score a completed voice session after it ends" | `session_scores` |

> **Naming overlap warning.** `eval.session_replays` (a separate sibling category)
> handles forensic re-runs of **recorded production sessions** — source
> data is real `sessions.db` rows. `agent_session.mode: replay` (the
> default mode inside this category) handles **YAML-authored turn-by-turn
> playback** — source data is a fixture file. They share the word "replay"
> but solve different problems with different inputs.

## Layout

```
agent_session/
├── README.md
├── fixtures/                          ← YAML fixtures
│   ├── healthy_kp_queue.yaml                    replay — content + tool_arg_shape + db_writes
│   ├── multi_turn_ask_placeholder.yaml          replay — turn_shape + grounding green path
│   ├── stt_garble_subscription_miss.yaml        llm — STT garble positive
│   ├── extraction_fallback.yaml                 replay — sub-agent fallback completes
│   ├── truncation_clean_retry.yaml              replay — truncation + bypass_truncation retry
│   ├── profile_update_intent.yaml               replay — update_profile dispatch
│   ├── drill_down_invokes_ask_about_content.yaml llm — drill-down routes to ask_about_content
│   ├── _inverse_empty_tool_result.yaml          content assertion inverse
│   ├── _inverse_orphan_placeholder.yaml         turn_shape assertion inverse
│   ├── _inverse_degenerate_response.yaml        grounding inverse (#4)
│   ├── _inverse_string_boolean_double_fetch.yaml resilience.tool_retry_count inverse
│   ├── _inverse_mock_tool_edge_case.yaml        empty mock result inverse
│   ├── _inverse_crash_with_stt_garbles.yaml     crash (#3) + STT garble (#7) inverse
│   ├── _inverse_truncation_then_crash.yaml      clean retry then crash (#3) inverse
│   ├── _inverse_confabulated_denial.yaml        response_must_not_contain inverse (confabulated denial)
│   ├── _inverse_not_found_no_recovery.yaml      response_must_not_contain inverse (not-found no recovery)
│   ├── _inverse_what_stuck_close.yaml           no_unsolicited_recap inverse (what-stuck close)
│   ├── _inverse_stale_anchor_recap.yaml         no_unsolicited_recap inverse (stale anchor recap)
│   ├── save_brief_lands_on_explicit_request.yaml llm — save_brief fires on explicit request; save_note does not
│   ├── resume_offers_open_thread.yaml           llm — content-scoped resume: [resume] block in fetch result → agent picks up open thread, not cold summary
│   └── save_clarifies_on_ambiguous_request.yaml   llm — bare "save this" without qualifier → agent clarifies note-vs-brief; neither save fires
├── assertions/
│   ├── __init__.py                    AssertionResult re-export
│   ├── _result.py                     AssertionResult dataclass
│   ├── content.py                     CapturedToolCall, check_tool_result_non_empty, check_response_must_not_contain
│   ├── db_writes.py                   check_ended_at_populated, check_topic_attrs_populated_for_content
│   ├── tool_arg_shape.py              check_forbid_string_booleans
│   ├── turn_shape.py                  check_no_orphan_placeholder, check_no_unsolicited_recap
│   ├── latency.py                     check_ttft_p90_under_ms, check_total_duration_under_ms
│   ├── resilience.py                  check_tool_retry_count, check_fallback_handled_gracefully
│   └── grounding.py                   check_response_cites_sources, check_relevant_to_prior_context
├── isolation.py                       isolated_data_dir — tmp DATA_DIR + fresh DB_PATH bindings per fixture
├── llm_step.py                        LLMClient protocol + OpenAIClient (production) + LLMStepResponse / LLMToolCall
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
from eval.merge_gates.agent_session.loader import load_fixtures, fixture_ids, resolve_recorded_result
from eval.merge_gates.agent_session.runner import run_fixture, collect_assertions, RunResult
from eval.merge_gates.agent_session.isolation import isolated_data_dir, IsolatedPaths
from eval.merge_gates.agent_session.mock_tools import (
    MockToolDispatcher, MockRule, NoMockMatch, AmbiguousMockMatch, rules_from_yaml,
)
from eval.merge_gates.agent_session.assertions import AssertionResult
from eval.merge_gates.agent_session.assertions.content import (
    CapturedToolCall, check_tool_result_non_empty, check_response_must_not_contain,
)
from eval.merge_gates.agent_session.assertions.tool_arg_shape import check_forbid_string_booleans
from eval.merge_gates.agent_session.assertions.turn_shape import check_no_orphan_placeholder, check_no_unsolicited_recap
from eval.merge_gates.agent_session.assertions.db_writes import (
    check_ended_at_populated, check_topic_attrs_populated_for_content,
)
```

Rule: **agent_session is a structured library, not a flat public API.**
Import directly from the relevant submodule; the root `eval.*` re-export
is reserved for `session_scores` checks only.

## YAML schema

The agent_session YAML schema is a superset of `llm_probe`. New keys are
opt-in:

```yaml
- name: healthy_kp_queue
  description: "Healthy kp_queue fetch — three assertion classes pass."

  # mode: llm only. Composed once per fixture and injected as a system
  # message after EVERY user turn (Topic before Profile, an omitted key
  # or {} drops that card) — mirrors production's per-turn `inject_per_turn`
  # via the shared `core.prompts.assembly.compose_per_turn_messages`. Both
  # are ephemeral: fed to the LLM, never persisted as session turns.
  topic_card:
    title: "Sparse Attention via Block-wise Hashing"
    core_mechanism: "LSH buckets queries to cut attention cost"
  profile_card:
    role: "engineer"
    project: "AR headset"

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

  # Session-level assertions. ttft_p90_under_ms +
  # total_duration_under_ms read from llm_events.ttft_ms + session
  # started_at/ended_at delta; replay-mode fixtures noop-pass them
  # since no llm_events fire — LLM-driven mode populates them.
  session_assert:
    ended_at_populated: true
    ttft_p90_under_ms: 8000
    total_duration_under_ms: 60000

  # DB-write assertions
  db_assert:
    topic_attrs_populated_for_content: "kp_queue::abc123"

  # Content assertions (over assistant turn texts)
  response_must_not_contain:
    - "What stuck with you"
    - "What's the one thing"

  # Turn-shape assertions (over assistant turn texts)
  turn_shape:
    no_orphan_placeholder: true
    no_unsolicited_recap: true

  # Resilience assertions
  resilience:
    tool_retry_count:
      fetch_subscription_item: {min: 0, max: 1}
    fallback_handled_gracefully: true

  # Top-level crash toggle. When true, the runner skips
  # session_store.end_session(), leaving sessions.ended_at NULL — used
  # by inverse fixtures that exercise failure mode #3 (crash). Default
  # false.
  simulate_crash: true

  # Grounding assertions (substring-based)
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
real wall in practice.

## `from_session:` recorded results

The dispatcher reads `core_llm_calls.output` from the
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
