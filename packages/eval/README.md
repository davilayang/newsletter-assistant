# newsletter-eval

Evaluation harness for the voice-AI knowledge assistant. **This README is the cross-category index** — each category has its own README with the full reference for that surface.

> **Recording results for the long term.** Headline results from any category (a κ, a recall/precision, the number that picked an arm or cleared a gate) go to the Notion **"Knowledge OS — Eval Runs"** DB (data-source `38fd130d-6131-8064-bc5a-000b445a05ff`) for cross-session, cross-repo history — one row per `(Benchmark, Metric, Value)` with `N`, `Model`, `Code rev`, `Run date`, and self-contained `Notes`. `results/*.json` here is gitignored scratch, not the record of record. Surface the rows and confirm before writing (same rule as the Decisions DB).

## Categories

Five workflow categories, one router each. Category names are derived from
what the category *does*, not from what it scores — see [`STYLEGUIDE.md`](STYLEGUIDE.md)
for the closed 5-role vocabulary each category owns exactly one of.

| Category | Role | When | What | Reference |
|---|---|---|---|---|
| `eval.ab_tests`          | decision-race | Offline, on demand | Candidate-vs-candidate comparisons (today: `extraction` — sub-agent extraction-prompt A/B) | [`src/eval/ab_tests/extraction/README.md`](src/eval/ab_tests/extraction/README.md) |
| `eval.grader_validation` | grader-validation | Offline, on demand | Checks a judge/jury against hand labels before it's trusted to score at scale — `verifier` (the `ask_about_content` grounding-verifier lexical check) and `statement_faithfulness` (statement-level fabrication/overstatement gold, `calibrate.py` runs the production Sonnet-5 judge over the 100-statement gold and reports κ / leak-recall) | [`src/eval/grader_validation/verifier/README.md`](src/eval/grader_validation/verifier/README.md), [`src/eval/grader_validation/statement_faithfulness/README.md`](src/eval/grader_validation/statement_faithfulness/README.md) |
| `eval.merge_gates`       | regression-floor | CI / pre-merge | One shipped subject scored against a committed baseline, no candidate arms — `turn_decisions` (tool selection + response text), `run_effects` (assertions spanning several of the agent's own generations — call counts, did-it-continue, did-it-stop), `answer_faithfulness` (the shipped `ask_about_content` answer shape) | [`src/eval/merge_gates/README.md`](src/eval/merge_gates/README.md) |
| `eval.session_replays`   | forensics | On demand, forensic | Re-run **recorded production sessions** through prompt / policy / intent / tool-binding variants. Source: real `sessions.db` rows. Output: side-by-side rendering, no pass/fail | [`src/eval/session_replays/README.md`](src/eval/session_replays/README.md) |
| `eval.session_scores`    | monitor | After every voice session | Mostly deterministic, code-based scorers over transcript + tool timeline, posted to Langfuse; two LLM-judged scores (`answer_verification.py` + `spoken_faithfulness.py`, both Sonnet-5) run off the sync path on daemon threads | [`src/eval/session_scores/README.md`](src/eval/session_scores/README.md) |

`eval._shared` is not an eval surface — cross-category substrate only
(`common.py`: `load_source` + `load_golden`; `eval_client.py`:
`build_eval_client` for the LLM-judge/model-mode paths that still call the
OpenAI SDK directly; `prod_chat_ctx.py`: `build_chat_ctx` — fixture turns to
the LiveKit `ChatContext` production sends the model; `prod_llm.py`:
`build_llm` / `run_turn` — drives the LLM object `agent.model_factory` builds
from `config/models.yaml`, so `turn_decisions` and `run_effects` (LLM mode)
exercise production's own model/API-surface/kwargs instead of a
harness-built request). No category-specific logic belongs there.

> **Naming note.** `eval.session_replays` (forensic re-run of *recorded production
> sessions*) is distinct from `run_effects.mode: replay` (YAML-authored
> turn-by-turn playback inside the `run_effects` harness). Different
> categories, different mechanisms — same word reused. When in doubt: if
> the source is a real `session_id` from production, that's
> `eval.session_replays`; if the source is a YAML fixture, that's
> `run_effects`.

## Consistency contract

Every eval category follows one normative shape — fixtures home, subject seam,
arms, run convention, baseline/gate, mock boundary — so the next person finding
the right surface (or building a new one) doesn't have to ask. The rules live in
[`STYLEGUIDE.md`](STYLEGUIDE.md).

## Quick start

```bash
# turn_decisions — pre-merge probes
uv run poe test-turn-decisions                                                # all probes (requires .env.eval)
uv run poe test-turn-decisions-one stt                                        # filter by name

# run_effects — pre-merge harness (replay-mode fixtures need no API key)
uv run poe test-run-effects                                            # all fixtures
uv run poe test-run-effects-one queue_item_request                     # filter by name

# answer_faithfulness — regression floor for the shipped ask_about_content answer shape
uv run poe test-answer-faithfulness

# verifier — offline baseline harness for the grounding-verifier lexical check
uv run poe test-verifier

# session_scores + statement_faithfulness + ab_tests unit tests — plain pytest, no marker/gate, run under `poe test`
uv run pytest tests/eval/ -v

# ab_tests/extraction — A/B a prompt candidate against a held-out corpus (hand-run, no CI gate)
uv run python -m scripts.run_extraction_eval --a current --b candidate_v1 --limit 1 --no-anthropic

# session_replays — open the right notebook in JupyterLab
uv run poe jupyter                                                       # see packages/eval/notebooks/README.md
```

Requires `.env.eval` with `EVAL_MODEL` + `EVAL_API_KEY` for `turn_decisions`, `run_effects` (LLM mode), `answer_faithfulness`, `verifier`, and `ab_tests` workflows (see `.env.eval.example`) — both vars gate whether these suites run at all, and neither picks a model. Missing either one fails the run when a gate's own `poe` task asked for it, and skips only when a broader run collected it incidentally. The model that answers a probe or fixture turn comes from `config/models.yaml` via `agent.model_factory`; the judge that grades it comes from that same file's `judges:` block, resolved by `packages/core/src/core/judges.py`, which refuses a judge that is also the subject.

## Improvement flywheel

```
Identify failure → Diagnose → Fix → Test → Deploy → Monitor → Close the gap
```

Every bug should produce a new probe, evaluator, or fixture entry that prevents the same failure class from recurring. `merge_gates/` catches pre-deploy regressions; `session_scores/` catches production drift; `ab_tests/` keeps prompt iterations honest; `session_replays/` localises forensic root cause; `grader_validation/` keeps the judges that score the others honest.

The structural split is load-bearing: `session_scores` is **fast, side-effect-free, and must not block session end** — its two LLM-judged scores (`answer_verification.py`, `spoken_faithfulness.py`) run off the sync path on background threads instead of inline; `merge_gates`, `ab_tests`, and `grader_validation` **call real LLMs** on the request/CI path and are run by hand or in CI when iterating on a prompt.

## Iteration workflow — landing prompt / code changes with receipts

The reusable recipe for using this substrate to land a prompt / code
change with empirical receipts (name the failure → smallest probe →
N-sample baseline → change → re-run → decide on deltas → land the
receipt in the CHANGELOG), plus the `eval_matrix` / `PROBE_SAMPLES` /
`MAIN_AGENT_PROMPT_LABELS` mechanics, when to add a new probe, and the
probe-corpus coverage caveat, lives with its primary surface:
[`src/eval/merge_gates/turn_decisions/README.md`](src/eval/merge_gates/turn_decisions/README.md).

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
from eval.merge_gates.turn_decisions import load_probes, run_turn_decisions_test, LlmProbeResponse
from eval.merge_gates.run_effects.loader import load_fixtures, fixture_ids, resolve_recorded_result
from eval.merge_gates.run_effects.runner import run_fixture, collect_assertions, check_expectations, RunResult
from eval.merge_gates.run_effects.assertions.content import CapturedToolCall, check_tool_result_non_empty
from eval.merge_gates.run_effects.assertions.latency import check_ttft_p90_under_ms
from eval.merge_gates.run_effects.assertions.resilience import check_tool_retry_count
from eval.merge_gates.answer_faithfulness.runner import check_regression

# grader_validation internals — import directly
from eval.grader_validation.verifier.lexical_baseline import verify_grounding, classify_outcome
from eval.grader_validation.statement_faithfulness import explode, label_io

# session_replays substrate
from eval.session_replays import SessionReplay, run_ab, recorded_tool_result
```

Rule: **`session_scores` is a flat public API; everything else is a structured library.** A new `session_scores` check must be re-exported from `eval/__init__.py`; a new `ab_tests` / `grader_validation` / `merge_gates` / `session_replays` module stays under its own subpackage and consumers import what they need.

## Folder layout

Each folder carries its own `README.md` — see it for the detail; the `←` note here is just a one-line handle.

```
packages/eval/
├── README.md                          ← cross-category index
├── STYLEGUIDE.md                      ← cross-surface conventions
├── notebooks/                         ← jupyter workbenches (offline)
│   ├── README.md
│   └── ... (session_replays consumers)
├── src/eval/
│   ├── __init__.py                    ← re-exports session_scores checks
│   ├── _shared/                       ← cross-category substrate (not a surface)
│   │   ├── common.py                  ← load_source, load_golden
│   │   ├── eval_client.py             ← build_eval_client (LLM-judge / model-mode SDK calls)
│   │   ├── prod_chat_ctx.py           ← build_chat_ctx — fixture turns → LiveKit ChatContext
│   │   └── prod_llm.py                ← build_llm, run_turn — drives production's LLM object
│   ├── ab_tests/                      ← decision-race: candidate vs candidate
│   │   └── extraction/                ← extraction-prompt A/B
│   │       ├── README.md
│   │       ├── fixtures/extraction_golden.yaml
│   │       └── judges/, schema.py, prompts.py, extract.py, scorers.py, card_scorers.py, runner.py
│   ├── grader_validation/             ← grader checked vs hand labels
│   │   ├── statement_faithfulness/    ← statement-level fabrication gold
│   │   │   ├── fixtures/screen_gold.jsonl
│   │   │   └── harvest.py, label_io.py, schema.py, calibrate.py, README.md
│   │   ├── hand_verdicts.jsonl        ← shared calibration corpus
│   │   └── verifier/                  ← grounding lexical-check baseline
│   │       ├── fixtures/verifier_golden.yaml
│   │       └── schema.py, runner.py, lexical_baseline.py, README.md
│   ├── merge_gates/                   ← regression-floor vs committed baseline
│   │   ├── ledger.py, ledger.yaml     ← generated probe-to-rule ledger, spans both surfaces below (turn_decisions/ + run_effects/)
│   │   ├── run_effects/             ← full-agent harness
│   │   │   ├── README.md
│   │   │   ├── fixtures/              ← 1 YAML file (queue_item_request.yaml), 4 cases via its `cases:` list (none `selftest__`/`bug__` currently)
│   │   │   ├── assertions/            ← content.py, latency.py, resilience.py (tool_arg_shape.py, turn_shape.py, db_writes.py and grounding.py were deleted 2026-09-12 when the corpus was cut to what only this surface can measure — that coverage moved to unit tests on the tool path, or was dropped; see run_effects/README.md)
│   │   │   └── isolation.py, loader.py, mock_tools.py, runner.py, llm_step.py
│   │   ├── answer_faithfulness/       ← shipped answer-shape floor
│   │   │   ├── README.md
│   │   │   ├── baseline.json          ← committed floor the shim asserts against
│   │   │   └── fixtures/, schema.py, runner.py, scorers.py, jury.py
│   │   ├── turn_decisions/                 ← LLM-direct probes
│   │   │   ├── README.md
│   │   │   ├── fixtures/              ← YAML probes (9 files)
│   │   │   └── helpers.py, loader.py, runner.py
│   ├── session_replays/               ← forensics: replay substrate
│   │   ├── README.md
│   │   └── ... (session.py, runner.py, overrides.py, grounding.py, tools.py, render.py, sub_agent_lookup.py)
│   └── session_scores/                ← monitor: online Langfuse scorers
│       ├── README.md
│       └── ... (8 scorer modules — 6 deterministic + 2 LLM-judged, daemon-thread)
└── pyproject.toml
```

**Tests live at the repo root** (not inside `packages/eval/`):
- `tests/agent/test_turn_decisions.py` — pytest shim for `merge_gates.turn_decisions`
- `tests/agent/test_run_effects.py` — pytest shim for `merge_gates.run_effects`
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
