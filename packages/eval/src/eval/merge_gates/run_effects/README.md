# `eval.merge_gates.run_effects` — full-agent harness fixtures

**Role — regression-floor.** One shipped subject (the full agent) scored
against committed YAML fixtures; merge-blocking, no candidate arms.

YAML-driven fixtures that drive a fixed sequence of turns, answer every
tool call from a mock dispatcher, persist session rows to a tmp
`sessions.db`, and assert on tool arguments + tool result content + turn
shape + session lifecycle.

What it tests: **tool arg shape + tool result content + turn shape +
latency + session lifecycle**. Sibling to `turn_decisions` (one LLM
decision per probe, no session rows); the two together cover the
pre-merge gate.

**The mock sits at the tool boundary, not the fetcher boundary.**
`runner._replay_turns` (and `_llm_turns`) send every `tool_calls` entry to
`MockToolDispatcher` and use its return value as the tool result — the real
tool body never runs. So nothing the agent would write to a database
happens during a fixture, and this gate cannot assert on such a write. That
coverage belongs in unit tests that call the tool path directly: e.g.
`tests/agent/test_extract_content_topic_card.py` patches only `core.llm`
and asserts real `topic_attrs` rows land in a tmp SQLite.

Two modes (per fixture, set via top-level `mode:` key):

- **`mode: replay`** (default) — the YAML authors every turn including
  the assistant's `tool_calls`. The runner replays them in order
  against the mock dispatcher. Fully offline; runs in CI without an
  API key.
- **`mode: llm`** — assistant `tool_calls` produced by the same LLM
  object production builds from `config/models.yaml`
  (`agent.model_factory`, via `OpenAIClient` in `llm_step.py`), driven
  with real `@function_tool` objects rather than pre-extracted JSON
  schemas. `EVAL_MODEL` / `EVAL_API_KEY` still gate whether the fixture
  runs at all (`OpenAIClient` requires both to construct), but the model
  that actually answers the fixture turn is whatever `config/models.yaml`
  configures, not the `EVAL_MODEL` value. Per hop the runner records an
  `llm_events` row in the tmp `sessions.db` so
  `session_assert.ttft_p90_under_ms` fires on real data. Missing
  `EVAL_MODEL` / `EVAL_API_KEY` fails these
  fixtures when the gate was run on purpose, and skips them otherwise.

Both modes share the same mock-tool dispatcher, DB write paths,
assertion engine, and fixture lifecycles.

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

LLM-mode signal is real but bounded. Today's harness runs **single-sample**
(catches gross regressions like "v5 still emits 'What stuck?' every time";
stochastic misses possible) and supports a **multi-prompt-label sweep**
(`MAIN_AGENT_PROMPT_LABELS=v4,v5 uv run poe test-run-effects` runs the
suite once per label, comparing bug-rate across labels at single-sample
resolution). One escalation is **not yet wired**: **N-sample per fixture**
(needed to measure a bug *rate*, not just presence — a one-line shim
extension).

**Per-turn card injection is not supported.** The harness once composed a
Topic Card / Profile Card system message per user turn through production's
`core.prompts.assembly.compose_per_turn_messages`, driven by `topic_card:` /
`profile_card:` fixture keys. That path was removed as dormant: no fixture
used the keys, and both production flags (`INJECT_TOPIC_CARD`,
`INJECT_PROFILE_CARD`) default false — production stopped injecting the Topic
Card after a card-ablation eval found the system-role card suppresses verified
retrieval via authority inversion, and the Profile Card was gated off the same
finding. Production's composer is untouched; only this harness's use of it is
gone. A personalization ablation that needs cards on-path has to reinstate the
harness support first.

Practical guidance: sanity-check an iteration with today's single-sample
harness; before merging, escalate to N-sample so the bug *rate* is measurable.

## When to reach for it vs siblings

| Need | Category |
|---|---|
| "Tool result must be non-empty after this fetch" | `run_effects` |
| "Tool call must write the correct row into `topic_attrs`" | **Neither** — a unit test on the tool path. Tool bodies are mocked here, so no agent DB write happens during a fixture. |
| "Tool arg `bypass_truncation` must be a real bool, not the string `'true'`" | `run_effects` |
| "Does the agent emit bug-shape X under the current `main_agent` prompt?" | `run_effects` (mode: llm) |
| "Did the v4→v5 prompt iteration fix bug X without regressing Y?" | `run_effects` (mode: llm; sweep `MAIN_AGENT_PROMPT_LABELS`) |
| "Agent must pick `save_note` when user says X" | `turn_decisions` |
| "Response must contain a specific person's name" | `turn_decisions` |
| "Re-run **one recorded production session** through prompt variants for forensic diagnosis" | `session_replays` |
| "Aggregate prompt A/B with judge scoring" | `ab_tests` |
| "Score a completed voice session after it ends" | `session_scores` |

> **Naming overlap warning.** `eval.session_replays` (a separate sibling category)
> handles forensic re-runs of **recorded production sessions** — source
> data is real `sessions.db` rows. `run_effects.mode: replay` (the
> default mode inside this category) handles **YAML-authored turn-by-turn
> playback** — source data is a fixture file. They share the word "replay"
> but solve different problems with different inputs.

## Layout

```
run_effects/
├── README.md
├── fixtures/                          ← YAML fixtures
│   ├── multi_turn_ask_placeholder.yaml          replay — turn_shape + grounding green path
│   ├── stt_garble_subscription_miss.yaml        llm — STT garble recovery: registry rejects the
│   │                                                  garbled name, agent resolves and retries
│   ├── truncation_clean_retry.yaml              replay — truncation + bypass_truncation retry
│   ├── drill_down_invokes_ask_about_content.yaml llm — drill-down routes to ask_about_content
│   ├── selftest__tool_retry_count.yaml          self-test — runaway retry past the envelope
│   ├── coverage_question_checks_source_before_answering.yaml  llm — listed-topic question routes to ask_about_content. KNOWN ~10% FAILURE, open — re-run before treating a red as your regression; the file header carries the measurements and the causes already ruled out
│   ├── bug__not_found_no_recovery.yaml          open bug — paraphrases confidently after a failed fetch
│   ├── delivery_turn_has_no_templated_closer.yaml  llm — delivery turn ends on a full stop, no templated "What stuck?" (was a bug fixture; fixed on v9)
│   ├── short_ack_gets_no_stale_recap.yaml       llm — short ack draws no unsolicited recap (was a bug fixture; fixed on v7)
│   ├── save_brief_lands_on_explicit_request.yaml llm — save_brief fires on explicit request; save_note does not
│   ├── resume_offers_open_thread.yaml           llm — content-scoped resume: [resume] block in fetch result → agent picks up open thread, not cold summary
│   └── save_clarifies_on_ambiguous_request.yaml   llm — bare "save this" without qualifier → agent clarifies note-vs-brief; neither save fires
├── assertions/
│   ├── __init__.py                    AssertionResult re-export
│   ├── _result.py                     AssertionResult dataclass
│   ├── content.py                     CapturedToolCall, check_tool_result_non_empty, check_response_must_not_contain
│   ├── db_writes.py                   check_ended_at_populated (session lifecycle only — see module docstring)
│   ├── tool_arg_shape.py              check_forbid_string_booleans
│   ├── turn_shape.py                  check_no_orphan_placeholder, check_no_unsolicited_recap
│   ├── latency.py                     check_ttft_p90_under_ms
│   ├── resilience.py                  check_tool_retry_count
│   └── grounding.py                   check_response_cites_sources
├── isolation.py                       isolated_data_dir — tmp DATA_DIR + fresh DB_PATH bindings per fixture
├── llm_step.py                        LLMClient protocol + OpenAIClient (production) + LLMStepResponse / LLMToolCall
├── loader.py                          load_fixtures (rejects unknown assertion keys) + ASSERTION_KEYS + fixture_ids + resolve_recorded_result contract
├── mock_tools.py                      MockToolDispatcher (subset match + nth ordinal + ambiguous hard-fail)
└── runner.py                          run_fixture + collect_assertions (replay + llm mode dispatch)
```

The pytest entry point is a thin shim at
`tests/agent/test_run_effects.py` that parametrises one test per
loaded fixture and hands the results to `runner.check_expectations`,
which applies the lifecycle rule for that fixture's name prefix.

## Running

```bash
uv run poe test-run-effects                                       # all fixtures
uv run poe test-run-effects-one truncation_clean_retry            # one by name (substring match)
```

Replay-mode fixtures run fully offline — no API key needed. LLM-mode
fixtures (top-level `mode: llm`) require `EVAL_MODEL` + `EVAL_API_KEY`
in `.env.eval` (same env-gate pattern as `turn_decisions`), but the model
that drives the fixture's assistant turns is whatever backend
`config/models.yaml` configures via `agent.model_factory` — not the
`EVAL_MODEL` value. Missing those vars fails each LLM-mode fixture when
the gate is run through its own `poe` task (which sets
`EVAL_GATE_REQUIRED=1`, so an unmeasured fixture can't pass as green) and
skips it under a broader run — replay fixtures stay offline forever.

## Public surface

```python
from eval.merge_gates.run_effects.loader import load_fixtures, fixture_ids, resolve_recorded_result
from eval.merge_gates.run_effects.runner import run_fixture, collect_assertions, RunResult
from eval.merge_gates.run_effects.isolation import isolated_data_dir, IsolatedPaths
from eval.merge_gates.run_effects.mock_tools import (
    MockToolDispatcher, MockRule, NoMockMatch, AmbiguousMockMatch, rules_from_yaml,
)
from eval.merge_gates.run_effects.assertions import AssertionResult
from eval.merge_gates.run_effects.assertions.content import (
    CapturedToolCall, check_tool_result_non_empty, check_response_must_not_contain,
)
from eval.merge_gates.run_effects.assertions.tool_arg_shape import check_forbid_string_booleans
from eval.merge_gates.run_effects.assertions.turn_shape import check_no_orphan_placeholder, check_no_unsolicited_recap
from eval.merge_gates.run_effects.assertions.db_writes import check_ended_at_populated
```

Rule: **run_effects is a structured library, not a flat public API.**
Import directly from the relevant submodule; the root `eval.*` re-export
is reserved for `session_scores` checks only.

## YAML schema

The run_effects YAML schema is a superset of `turn_decisions`. New keys are
opt-in:

```yaml
- name: example_fixture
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

  # Session-level assertions. ttft_p90_under_ms reads
  # llm_events.ttft_ms; replay-mode fixtures noop-pass it since no
  # llm_events fire — LLM-driven mode populates them.
  session_assert:
    ended_at_populated: true
    ttft_p90_under_ms: 8000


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
```

Every assertion key above is listed in `loader.ASSERTION_KEYS`, and
`load_fixtures` rejects a fixture that:

- declares a top-level key outside `ASSERTION_KEYS` + `_NON_ASSERTION_KEYS`
  (catches `response_must_not_contians`),
- declares a nested assertion key outside `ASSERTION_KEYS`
  (catches `turn_shape.no_orphan_placholder`),
- declares a `tool_argument_shape` rule outside `_TOOL_ARGUMENT_RULES`
  (catches `forbid_string_boolens`),
- declares any assertion with a falsy value (`false`, `{}`, `[]`) — nested
  (`turn_shape: {no_orphan_placeholder: false}`) or bare
  (`response_must_not_contain: []`).

All four are the same defect: the runner and the checkers opt in by reading
a key **by name** and default to checking nothing when it is absent, so a
misspelling or an off switch reports green while asserting nothing.

Adding an assertion means adding its key to `ASSERTION_KEYS` and wiring at
least one fixture to it — `tests/eval/test_run_effects_assertion_wiring.py`
fails on a key no fixture exercises.

**Known limit:** `ASSERTION_KEYS` is hand-maintained and mirrors the
`.get(...)` chain in `runner.collect_assertions`. A checker added to the
runner but not to the tuple is unvalidated by the loader and invisible to the
wiring test. Nothing mechanically ties them; the pairing is review discipline.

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

- **`selftest__` prefix** — the failure is written into the fixture on purpose,
  to prove an assertion can still fire. Permanent: it must keep failing forever.
  One going green means the assertion it guards has stopped detecting its
  failure mode.

  **Only add one for a failure the checker's unit test cannot express.** The
  corpus once carried seven, one per assertion, and six duplicated coverage
  already in `tests/eval/test_run_effects_*.py` — where each checker is tested
  in both directions, more thoroughly, without a live model. The one that
  remains (`selftest__tool_retry_count`) is kept because counting repeat calls
  needs the runner to drive the dispatcher across several turns, which a
  direct call to the checker does not do.

- **`bug__` prefix** — reproduces a bug the agent currently has, and passes only
  while the agent still has it. Carries a `tracker:` link to the bug's row.

  **`bug__` fixtures are temporary.** When the tracked bug is fixed, the fixture
  is rewritten in the **same pull request** to assert the corrected behaviour,
  and loses the prefix. A `bug__` fixture going red is not a broken test — it is
  the bug being fixed, and the PR that fixed it owes the rewrite. The failure
  message says so and links the tracker. Precedent:
  `_inverse_ambiguous_save_silently_defaults` became
  `save_clarifies_on_ambiguous_request` once investigation showed the agent did
  not actually have the bug, and `bug__stale_anchor_recap` became
  `short_ack_gets_no_stale_recap` when the recap stopped firing under the v7
  prompt.

Both expecting-failure prefixes must declare the ONE assertion that carries the
intended failure:

```yaml
- name: bug__confabulated_denial
  reproduces_failure: tool_retry_count   # the ONE assertion carrying the bug
  tracker: https://app.notion.com/...    # bug__ only
```

`runner.check_expectations` then requires that **exactly that assertion failed
and nothing else did**. Each half of that rule closes a real hole:

- Without the named assertion, *any* failure satisfies the fixture — so it stays
  green long after the behaviour it names stopped failing.
- Without rejecting unrelated failures, a fixture can be failing for a reason
  that has nothing to do with its subject and still report success. That is not
  hypothetical: `what_stuck_close` and `stale_anchor_recap` both mocked only
  `fetch_subscription_item` while the agent lists first, so the unmocked listing
  call returned empty, failed `tool_result_non_empty`, and kept both fixtures
  green while the content-delivery turn under test never happened.

Two further fixture errors are rejected outright rather than reported as
findings about the agent: a fixture that ran **no assertions at all** (it would
pass vacuously), and a `reproduces_failure` naming an assertion that **did not
run** (a typo would otherwise read as "the bug is fixed").

### Unmocked tool calls

`all_tool_calls_mocked` runs on every fixture and fails when the agent called a
tool the fixture has no rule for, naming the tool and its arguments. The call
returns a conspicuous `[HARNESS] NO MOCK DEFINED...` string rather than `""`,
because an empty result reads as a tool that legitimately returned nothing — and
an agent answering sensibly about nothing looks like a pass. A miss **fails the
run outright, whatever the fixture's lifecycle**: an expecting-failure fixture is
satisfied by a failing assertion, so without that rule the miss could be the very
failure that makes such a fixture green. A deliberate empty stays available as
`result: ""`, which is a matched rule and therefore not a miss. The same check
also fails when a fixture declares mock rules and the agent calls **no** tools at
all — "every one of zero calls was mocked" is true and meaningless, and a fixture
that wrote rules expected to reach them.

### `nth: any`

A rule's `nth` says which call to that tool it serves (default 1). In LLM mode the
model decides how many times it calls a tool, so naming call numbers there is a
guess — and a guess that is too low used to leave the extra call unmocked and
silent. `nth: any` serves every call; an exact-`nth` rule takes precedence over it,
so a fixture can script an interesting first call and blanket the rest. Any other
`nth` (0, negative, a word) is rejected when the fixture loads rather than raising
mid-run — call numbers are 1-based, so those rules could never match.

## Sharing a fixture with `turn_decisions`

When a fixture probes the same prompt variant in both categories (e.g.
tool-selection check + tool-argument check on the same turn shape), avoid
YAML duplication via symlink:

```bash
ln -s ../../turn_decisions/fixtures/foo.yaml run_effects/fixtures/foo.yaml
```

Sharable fixtures stay co-located with their primary owner. The
run_effects-only YAML keys (`mock_tools`, `tool_argument_shape`,
`session_assert`, `turn_shape`) are ignored by `turn_decisions`'s loader; the
`turn_decisions`-only keys (`expected_tools`, `response_must_not_contain`,
…) are ignored by this loader.
