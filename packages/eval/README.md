# newsletter-eval

Evaluation harness for the voice-AI knowledge assistant. **This README is the cross-category index** — each category has its own README with the full reference for that surface.

## Categories

Five workflow categories, one router each. Category names are derived from
what the category *does*, not from what it scores — see [`STYLEGUIDE.md`](STYLEGUIDE.md)
for the closed 5-role vocabulary each category owns exactly one of.

| Category | Role | When | What | Reference |
|---|---|---|---|---|
| `eval.session_scores` | monitor | After every voice session | Deterministic, code-based scorers over transcript + tool timeline, posted to Langfuse | [`src/eval/session_scores/README.md`](src/eval/session_scores/README.md) |
| `eval.ab_tests`       | decision-race | Offline, on demand | Candidate-vs-candidate comparisons (today: `extraction` — sub-agent extraction-prompt A/B) | [`src/eval/ab_tests/extraction/README.md`](src/eval/ab_tests/extraction/README.md) |
| `eval.merge_gates`    | regression-floor | CI / pre-merge | One shipped subject scored against a committed baseline, no candidate arms — `llm_probe` (tool selection + response text), `agent_session` (full-agent DB writes + tool arg shape + turn shape), `answer_faithfulness` (the shipped `ask_about_content` answer shape), `session_summary` (the summariser prompt contract) | [`src/eval/merge_gates/llm_probe/README.md`](src/eval/merge_gates/llm_probe/README.md), [`src/eval/merge_gates/agent_session/README.md`](src/eval/merge_gates/agent_session/README.md), [`src/eval/merge_gates/answer_faithfulness/README.md`](src/eval/merge_gates/answer_faithfulness/README.md), [`src/eval/merge_gates/session_summary/README.md`](src/eval/merge_gates/session_summary/README.md) |
| `eval.grader_validation` | grader-validation | Offline, on demand | Checks a judge/jury against hand labels before it's trusted to score at scale — `verifier` (the `ask_about_content` grounding-verifier lexical check) and `claim_faithfulness` (claim-level fabrication/overstatement gold) | [`src/eval/grader_validation/verifier/README.md`](src/eval/grader_validation/verifier/README.md), [`src/eval/grader_validation/claim_faithfulness/README.md`](src/eval/grader_validation/claim_faithfulness/README.md) |
| `eval.session_replays`  | forensics | On demand, forensic | Re-run **recorded production sessions** through prompt / policy / intent / tool-binding variants. Source: real `sessions.db` rows. Output: side-by-side rendering, no pass/fail | [`src/eval/session_replays/README.md`](src/eval/session_replays/README.md) |

`eval._shared` is not an eval surface — cross-category substrate only
(`common.py`: `load_source` + `load_golden`; `eval_client.py`:
`build_eval_client`). No category-specific logic belongs there.

> **Naming note.** `eval.session_replays` (forensic re-run of *recorded production
> sessions*) is distinct from `agent_session.mode: replay` (YAML-authored
> turn-by-turn playback inside the `agent_session` harness). Different
> categories, different mechanisms — same word reused. When in doubt: if
> the source is a real `session_id` from production, that's
> `eval.session_replays`; if the source is a YAML fixture, that's
> `agent_session`.

## Consistency contract

Every eval category follows one normative shape — fixtures home, subject seam,
arms, run convention, baseline/gate, mock boundary — so the next person finding
the right surface (or building a new one) doesn't have to ask. The rules live in
[`STYLEGUIDE.md`](STYLEGUIDE.md).

## Quick start

```bash
# llm_probe — pre-merge probes
uv run poe test-llm-probe                                                # all probes (requires .env.eval)
uv run poe test-llm-probe-one stt                                        # filter by name

# agent_session — pre-merge harness (replay-mode fixtures need no API key)
uv run poe test-agent-session                                            # all fixtures
uv run poe test-agent-session-one healthy_kp_queue                       # filter by name

# answer_faithfulness — regression floor for the shipped ask_about_content answer shape
uv run poe test-answer-faithfulness

# verifier — offline baseline harness for the grounding-verifier lexical check
uv run poe test-verifier

# session_scores + claim_faithfulness + ab_tests unit tests — plain pytest, no marker/gate, run under `poe test`
uv run pytest tests/eval/ -v

# ab_tests/extraction — A/B a prompt candidate against a held-out corpus (hand-run, no CI gate)
uv run python -m scripts.run_extraction_eval --a current --b candidate_v1 --limit 1 --no-anthropic

# session_replays — open the right notebook in JupyterLab
uv run poe jupyter                                                       # see packages/eval/notebooks/README.md
```

Requires `.env.eval` with `EVAL_MODEL` + `EVAL_API_KEY` for `llm_probe`, `agent_session` (LLM mode), `answer_faithfulness`, `verifier`, and `ab_tests` workflows (see `.env.eval.example`).

## Improvement flywheel

```
Identify failure → Diagnose → Fix → Test → Deploy → Monitor → Close the gap
```

Every bug should produce a new probe, evaluator, or fixture entry that prevents the same failure class from recurring. `merge_gates/` catches pre-deploy regressions; `session_scores/` catches production drift; `ab_tests/` keeps prompt iterations honest; `session_replays/` localises forensic root cause; `grader_validation/` keeps the judges that score the others honest.

The structural split is load-bearing: `session_scores` is **fast, side-effect-free, no external API calls** (must not block session end); `merge_gates`, `ab_tests`, and `grader_validation` **call real LLMs** and are run by hand or in CI when iterating on a prompt.

## Iteration workflow — using this substrate to land prompt / code changes with empirical receipts

The eval substrate is reusable for **any** prompt iteration, not just the cycle that produced it. Same shape applies to: a new `main_agent` label, an `ask_about_content` sub-agent rewrite, a `session_summary` prompt edit, a tool-docstring tightening, a Response Policy schema change. Walk-through:

1. **Name the failure** in one sentence. If you can't, you don't have a target — stop and observe production first (`session_replays`, datasette `frontdoor-health`). "v5 over-clarifies on explicit save cues" is a target; "v5 feels off" is not.

2. **Write the smallest probe that reproduces it.** Drop a YAML entry in the right `fixtures/` directory:
   - Single-turn tool selection or response text → `merge_gates/llm_probe/fixtures/`
   - Full multi-turn agent flow with DB writes → `merge_gates/agent_session/fixtures/` (positive case = name, inverse case = `_inverse_<name>`)
   - Single-turn forensic re-run of a recorded production turn → `session_replays/` notebook
   - Offline prompt A/B with judge scoring → `ab_tests/extraction/fixtures/`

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

The public surface is `from eval import ...` — every `session_scores` check is re-exported at the package root. Submodule paths (`eval.session_scores.X`) are also valid and used by tests, but consumers should prefer the root import.

```python
# Post-session evaluators — public surface
from eval import check_write_gate_compliance, check_pii_leakage

# ab_tests internals — import directly, no root re-export
from eval.ab_tests.extraction.scorers import adaptive_shape_score
from eval.ab_tests.extraction.card_scorers import (
    combined_card_quality_score,
    score_hook_lengths, HookLengthResult,
    aggregate_hook_lengths, HookLengthAggregate,
    extract_topic_card_dict,
)
from eval.ab_tests.extraction.runner import run_ab_for_item
from eval.ab_tests.extraction.schema import GoldenItem, ABVerdict

# merge_gates internals — import directly
from eval.merge_gates.llm_probe import load_probes, run_llm_probe_test, LlmProbeResponse
from eval.merge_gates.agent_session.loader import load_fixtures, fixture_ids, resolve_recorded_result
from eval.merge_gates.agent_session.runner import run_fixture, collect_assertions, RunResult
from eval.merge_gates.agent_session.assertions.content import CapturedToolCall, check_tool_result_non_empty
from eval.merge_gates.agent_session.assertions.db_writes import (
    check_ended_at_populated, check_topic_attrs_populated_for_content,
)
from eval.merge_gates.agent_session.assertions.tool_arg_shape import check_forbid_string_booleans
from eval.merge_gates.answer_faithfulness.runner import check_regression

# grader_validation internals — import directly
from eval.grader_validation.verifier.lexical_baseline import verify_grounding, classify_outcome
from eval.grader_validation.claim_faithfulness import explode, label_io

# session_replays substrate
from eval.session_replays import SessionReplay, run_ab, recorded_tool_result
```

Rule: **`session_scores` is a flat public API; everything else is a structured library.** A new `session_scores` check must be re-exported from `eval/__init__.py`; a new `ab_tests` / `merge_gates` / `grader_validation` / `session_replays` module stays under its own subpackage and consumers import what they need.

## Folder layout

```
packages/eval/
├── README.md                          ← this file (cross-category index)
├── STYLEGUIDE.md                      ← cross-surface conventions (fixtures home, subject seam, gate vocab, roles)
├── notebooks/                         ← jupyter workbenches (offline, eyeball-pass)
│   ├── README.md
│   └── ... (session_replays consumers — ab_prompt, ab_policy, ab_anchor, ab_extraction, dump, etc.)
├── src/eval/
│   ├── __init__.py                    ← re-exports the session_scores checks
│   ├── _shared/                       ← cross-category substrate (not an eval surface) — common.py (load_source + load_golden), eval_client.py (build_eval_client)
│   ├── session_scores/                ← online-posted Langfuse scorers only (monitor) — see session_scores/README.md
│   │   ├── README.md
│   │   └── ... (7 scorer modules)
│   ├── ab_tests/                      ← decision-race: candidate-vs-candidate comparisons
│   │   └── extraction/                ← sub-agent extraction-prompt A/B — see extraction/README.md
│   │       ├── README.md
│   │       ├── fixtures/extraction_golden.yaml
│   │       └── judges/, schema.py, prompts.py, extract.py, scorers.py, card_scorers.py, runner.py
│   ├── merge_gates/                   ← regression-floor: one shipped subject vs a committed baseline
│   │   ├── llm_probe/                 ← LLM-direct probes — see llm_probe/README.md
│   │   │   ├── README.md
│   │   │   ├── fixtures/              ← YAML probes (13 files)
│   │   │   └── helpers.py, loader.py, runner.py
│   │   ├── agent_session/             ← full-agent harness — see agent_session/README.md
│   │   │   ├── README.md
│   │   │   ├── fixtures/              ← YAML fixtures (10 positive + 11 inverse)
│   │   │   ├── assertions/            ← content / tool_arg_shape / db_writes / turn_shape / latency / resilience / grounding
│   │   │   └── isolation.py, loader.py, mock_tools.py, runner.py, llm_step.py
│   │   ├── answer_faithfulness/       ← regression floor for the shipped ask_about_content answer shape — see answer_faithfulness/README.md
│   │   │   ├── README.md
│   │   │   ├── baseline.json          ← committed floor the shim asserts against
│   │   │   └── fixtures/, schema.py, runner.py, scorers.py, jury.py
│   │   └── session_summary/           ← summariser-contract check (unit-test-run, not Langfuse-posted) — see session_summary/README.md
│   │       └── session_summary_compliance.py
│   ├── grader_validation/             ← grader-validation: judge/jury checked against hand labels before scoring at scale
│   │   ├── verifier/                  ← grounding-verifier lexical-check offline baseline (poe test-verifier) — no live component gates on it
│   │   │   ├── fixtures/verifier_golden.yaml
│   │   │   └── schema.py, runner.py, lexical_baseline.py, README.md
│   │   ├── claim_faithfulness/        ← claim-level fabrication/overstatement gold — see claim_faithfulness/README.md
│   │   │   ├── fixtures/screen_gold.jsonl
│   │   │   └── harvest.py, label_io.py, schema.py, README.md
│   │   └── hand_verdicts.jsonl        ← shared human-labelled calibration corpus
│   └── session_replays/               ← forensics: session-replay substrate — see session_replays/README.md
│       ├── README.md
│       └── ... (session.py, runner.py, overrides.py, grounding.py, tools.py, render.py, sub_agent_lookup.py)
└── pyproject.toml
```

**Tests live at the repo root** (not inside `packages/eval/`):
- `tests/agent/test_llm_probes.py` — pytest shim for `merge_gates.llm_probe`
- `tests/agent/test_agent_sessions.py` — pytest shim for `merge_gates.agent_session`
- `tests/agent/test_verifier_eval.py` — pytest shim for `grader_validation.verifier`
- `tests/agent/test_answer_faithfulness_eval.py` — pytest shim for `merge_gates.answer_faithfulness`
- `tests/eval/` — module unit tests for `session_scores`, `ab_tests`, `merge_gates`, `grader_validation`, `session_replays`

## Content-value analytics

Per-article engagement — what the user did after fetching an article (fetch→ask→save) — surfaces as a 7-day rolling average on the Datasette `content-engagement` dashboard. It is computed directly in the dashboard SQL (`config/datasette-metadata.yaml`, `content-engagement` widgets) over `sessions.db tool_calls`, not by a Langfuse scorer.

## Future categories

When the next eval need arises and doesn't fit any of the existing categories, add a sibling — don't shoehorn it. Candidates already named:

- **`prod_ab/`** — live A/B over real sessions (when we can afford the risk surface)
- **LLM-as-judge groundedness** (planned) — golden dataset + annotation queue for the sub-agent extraction (currently only `ab_tests/extraction`'s adaptive-shape scorer covers this)
- **Per-turn scoring** (planned) — post selected `session_scores` scores (e.g. `content_retrieval_success`, `context_pressure`) to individual `session_turn_NNN` traces instead of session-level aggregates

## Reference

- Trajectory + design context: `~/GitHub/data-context-builder/documents/knowledge-os/trajectories/newsletter-assistant.md`
- OS-wide framing: `~/GitHub/data-context-builder/documents/knowledge-os/framing.md`
- DBML schemas (for any category that reads `sessions.db` / `corpus.db`): `docs/schema/*.dbml`
