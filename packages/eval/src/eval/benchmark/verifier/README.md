# `eval.benchmark.verifier` — standing offline gate for the grounding verifier

Runs the **real** in-tool grounding verifier end-to-end against real content
+ a real sub-agent, and asserts the spoken outcome per-item against a
hand-labelled golden set. This is the **release gate** for enabling
`ASK_ABOUT_CONTENT_VERIFY` live: the flag must not be turned on, and the
verifier must not be iterated on, until this gate is green.

## Why a benchmark, not the other eval surfaces

The verifier is **tool-internal** — it runs inside the `ask_about_content`
tool body, between the sub-agent call and the returned string. The other
surfaces can't reach it: `agent_session` mocks at the fetcher boundary (the
real verifier never runs — a fixture there is a tautology); `llm_probe` is
LLM-direct and never executes tool code; `replay` reads recorded tool
returns. Only a benchmark-shaped harness — real LLM on real content, scored
offline — exercises `build_citable_units → call_structured → verify_grounding
→ render_verified_reply`.

## The gate: per-item, not a rate threshold

The corpus is a small hand-labelled smoke set (~15-25 items). Deriving a
pass-rate threshold "just above observed-good" from one run on it is
curve-fitting — one or two misses swing a rate several points. So the gate is
a **per-item assert** in the pytest shim: `matched_expectation` (the outcome
matches `expect` AND the reply is non-empty). The two rates
(`over_refusal_rate`, `refusal_miss_rate`) are **report output** — directional
trend across runs — never the gate.

Three outcome classes (from `render_verified_reply`):
- **grounded** — all claims grounded → speak `rendered_answer` as-is.
- **hedge** — some claims ungrounded → gap-named hedge.
- **refuse** — zero claims → source-boundary refusal.

| Metric (report only) | Fixtures | Failure meaning |
|---|---|---|
| over-refusal rate | answerable (`expect=grounded`) | verifier hedges/refuses true answers |
| refusal-miss rate | adversarial (`expect=refuse`) | verifier speaks answers not in source — incl. Layer-1 token-boundary regressions |
| suspected-false-pass | grounded claims, LLM-judged | semantic hallucination Layer 1 waved through (report; triggers the deferred Layer-2 build) |

## Splits

`dev` / `held_out` / `adversarial` mirror the extraction suite. Plus
**`layer1_gap`** — a tokenless claim that cites a real unit passes
`verify_grounding` *vacuously* (Layer 1 can't judge semantic support — that's
deferred Layer 2). These items are a **behaviour-lock**: they assert the
documented current outcome (spoken as grounded) so the gap can't silently
widen or close, and they count toward **neither** rate denominator. They flip
to `expect: hedge` when Layer 2 lands.

## Run

```bash
uv run poe test-verifier
```

Requires `.env.eval` (`EVAL_MODEL` + `EVAL_API_KEY`) and a `corpus.db`
carrying the fixture `content_id`s. Local dev `corpus.db` is empty, so
gate-mode runs need a prod snapshot — set `VERIFIER_CORPUS_DB` to point at
it. A `content_id` absent from the corpus is a **hard error** in gate mode
(`require_full=True`): a release gate must not go green on a partial corpus.

**Skip ≠ pass (release-runbook guard).** The pytest shim module-*skips* when
`.env.eval` is missing (so it doesn't pollute `poe check`). Pytest treats a
skipped test as non-failing — so a misconfigured run reports green *by absence*,
not by passing. When using this as the release gate, you MUST confirm the run
actually executed: check for `N passed` (not `N skipped`) for
`tests/agent/test_verifier_eval.py`. A skipped run is not a green gate.

## Layout

```
verifier/
├── README.md
├── schema.py                        VerifierItem, ItemScore, VerifierEvalReport
├── runner.py                        load_verifier_golden, score_item, aggregate, run_one, run_verifier_eval
├── judge.py                         (Task 6) entailment probe — suspected-false-pass diagnostic
├── judge_prompts/entail_v1.md       (Task 6) versioned entailment prompt
└── fixtures/verifier_golden.yaml    VerifierItem corpus (dev / held_out / adversarial / layer1_gap)
```

Driver note: unlike the extraction suite (script-driven A/B workbench), this
suite is **pytest-driven** (`poe test-verifier`, `verifier` marker) because
it's a red/green release gate that must fail CI — the `llm_probe` /
`agent_session` convention, deliberately, even though it lives under
`benchmark/`. Deterministic token-boundary / uncited-claim guarantees for the
verifier logic live in `tests/agent/test_grounding.py`; this suite covers the
real end-to-end behaviour that unit tests can't reach.
