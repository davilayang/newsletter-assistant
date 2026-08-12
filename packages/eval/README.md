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
| `eval.grader_validation` | grader-validation | Offline, on demand | Checks a judge/jury against hand labels before it's trusted to score at scale — `verifier` (the `ask_about_content` grounding-verifier lexical check) and `claim_faithfulness` (claim-level fabrication/overstatement gold, `calibrate.py` runs the production Sonnet-5 judge over the 100-claim gold and reports κ / leak-recall) | [`src/eval/grader_validation/verifier/README.md`](src/eval/grader_validation/verifier/README.md), [`src/eval/grader_validation/claim_faithfulness/README.md`](src/eval/grader_validation/claim_faithfulness/README.md) |
| `eval.merge_gates`       | regression-floor | CI / pre-merge | One shipped subject scored against a committed baseline, no candidate arms — `llm_probe` (tool selection + response text), `agent_session` (full-agent DB writes + tool arg shape + turn shape), `answer_faithfulness` (the shipped `ask_about_content` answer shape), `session_summary` (the summariser prompt contract) | [`src/eval/merge_gates/llm_probe/README.md`](src/eval/merge_gates/llm_probe/README.md), [`src/eval/merge_gates/agent_session/README.md`](src/eval/merge_gates/agent_session/README.md), [`src/eval/merge_gates/answer_faithfulness/README.md`](src/eval/merge_gates/answer_faithfulness/README.md), [`src/eval/merge_gates/session_summary/README.md`](src/eval/merge_gates/session_summary/README.md) |
| `eval.session_replays`   | forensics | On demand, forensic | Re-run **recorded production sessions** through prompt / policy / intent / tool-binding variants. Source: real `sessions.db` rows. Output: side-by-side rendering, no pass/fail | [`src/eval/session_replays/README.md`](src/eval/session_replays/README.md) |
| `eval.session_scores`    | monitor | After every voice session | Mostly deterministic, code-based scorers over transcript + tool timeline, posted to Langfuse; two LLM-judged scores (`answer_verification.py` + `spoken_faithfulness.py`, both Sonnet-5) run off the sync path on daemon threads | [`src/eval/session_scores/README.md`](src/eval/session_scores/README.md) |

`eval._shared` is not an eval surface — cross-category substrate only
(`common.py`: `load_source` + `load_golden`; `eval_client.py`:
`build_eval_client` for the LLM-judge/model-mode paths that still call the
OpenAI SDK directly; `prod_chat_ctx.py`: `build_chat_ctx` — fixture turns to
the LiveKit `ChatContext` production sends the model; `prod_llm.py`:
`build_llm` / `run_turn` — drives the LLM object `agent.model_factory` builds
from `config/models.yaml`, so `llm_probe` and `agent_session` (LLM mode)
exercise production's own model/API-surface/kwargs instead of a
harness-built request). No category-specific logic belongs there.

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

Requires `.env.eval` with `EVAL_MODEL` + `EVAL_API_KEY` for `llm_probe`, `agent_session` (LLM mode), `answer_faithfulness`, `verifier`, and `ab_tests` workflows (see `.env.eval.example`) — both vars still gate test collection (and `EVAL_MODEL` still picks the model for `llm_probe`'s `response_llm_judge` rubric checks), but for `llm_probe` and `agent_session` (LLM mode) `EVAL_MODEL` no longer selects the model that answers the probe/fixture turn itself — that model, and its API surface, come from `config/models.yaml` via `agent.model_factory`.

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
[`src/eval/merge_gates/llm_probe/README.md`](src/eval/merge_gates/llm_probe/README.md).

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
│   │   ├── claim_faithfulness/        ← claim-level fabrication gold
│   │   │   ├── fixtures/screen_gold.jsonl
│   │   │   └── harvest.py, label_io.py, schema.py, calibrate.py, README.md
│   │   ├── hand_verdicts.jsonl        ← shared calibration corpus
│   │   └── verifier/                  ← grounding lexical-check baseline
│   │       ├── fixtures/verifier_golden.yaml
│   │       └── schema.py, runner.py, lexical_baseline.py, README.md
│   ├── merge_gates/                   ← regression-floor vs committed baseline
│   │   ├── agent_session/             ← full-agent harness
│   │   │   ├── README.md
│   │   │   ├── fixtures/              ← YAML fixtures (10 positive + 11 inverse)
│   │   │   ├── assertions/            ← content / tool_arg_shape / db_writes / turn_shape / latency / resilience / grounding
│   │   │   └── isolation.py, loader.py, mock_tools.py, runner.py, llm_step.py
│   │   ├── answer_faithfulness/       ← shipped answer-shape floor
│   │   │   ├── README.md
│   │   │   ├── baseline.json          ← committed floor the shim asserts against
│   │   │   └── fixtures/, schema.py, runner.py, scorers.py, jury.py
│   │   ├── llm_probe/                 ← LLM-direct probes
│   │   │   ├── README.md
│   │   │   ├── fixtures/              ← YAML probes (13 files)
│   │   │   └── helpers.py, loader.py, runner.py
│   │   └── session_summary/           ← summariser-contract check
│   │       ├── README.md
│   │       └── session_summary_compliance.py
│   ├── session_replays/               ← forensics: replay substrate
│   │   ├── README.md
│   │   └── ... (session.py, runner.py, overrides.py, grounding.py, tools.py, render.py, sub_agent_lookup.py)
│   └── session_scores/                ← monitor: online Langfuse scorers
│       ├── README.md
│       └── ... (8 scorer modules — 6 deterministic + 2 LLM-judged, daemon-thread)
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
