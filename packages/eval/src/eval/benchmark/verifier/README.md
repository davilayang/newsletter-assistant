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

## The gate: split by direction (safety hard, quality reported)

Measured live (2026-07-13, N=6 on real content): the two directions behave
differently, so they gate differently.

- **adversarial (`expect=refuse`) — HARD per-item assert.** An unanswerable
  question has nothing to cite, so `refuse` is **stable** across runs, and a
  miss is a real grounding regression (the tool would speak an answer not in
  the source). This is the safety property; it fails CI.
- **grounded / held_out (`expect=grounded`) — REPORT-ONLY.** Over-refusal
  jitters run-to-run with the sub-agent's citation precision (measured ~12% at
  the tuned prompt, and prompt tuning can't drive it to a reliable 0% — one
  two-part question hedged ~50% regardless of wording). A strict per-item
  grounded assert would be a **flaky gate**, so the pytest shim emits a
  `warnings.warn` instead of failing. Read the warnings (or the
  `over_refusal_rate` from `aggregate`) to judge the rate before enabling the
  flag.

The deterministic lexical guarantees (token boundaries, plural folding, uncited
claims) are locked separately and precisely in `tests/agent/test_grounding.py`,
where they can't flake.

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

`dev` / `held_out` / `adversarial` mirror the extraction suite. The
**`layer1_gap`** split (a tokenless claim citing a real unit that passes
`verify_grounding` *vacuously* — Layer 1 can't judge semantic support, that's
deferred Layer 2) has **no live item**: an honest sub-agent won't reliably
produce that shape. A broad "overall takeaway" question was tried and observed
to *refuse or hedge* across runs (a whole-talk summary isn't a literal fact in
one unit), never grounded — flaky, unfit for a red/green release gate. That
vacuous-pass behaviour is locked **deterministically** in
`tests/agent/test_grounding.py::test_tokenless_claim_passes_layer1` (a
hand-crafted `GroundedAnswer`), where it can't flake. The `layer1_gap` value
stays in the `Split` type and is excluded from both rate denominators, ready
for a deterministic fixture should one be added; it flips to `expect: hedge`
when Layer 2 lands.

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
