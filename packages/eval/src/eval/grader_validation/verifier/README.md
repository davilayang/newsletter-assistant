# `eval.grader_validation.verifier` — offline baseline harness for the grounding verifier's lexical check

**Role — grader-validation.** Checks the in-tool lexical-check grader against
a hand-labelled golden set before (and after) it's trusted to score at scale;
report-only now that the tool it once gated is observe-only.

TODO(retire): superseded once the semantic grounding replacement ships.

## Subject

Runs the **real** in-tool grounding verifier end-to-end against real content
+ a real sub-agent, and reports the spoken outcome per-item against a
hand-labelled golden set. `ask_about_content` is **observe-only** now — the
live tool no longer gates on this check, so there is nothing left for this
harness to block. It survives as the **offline baseline**: a future semantic
verifier (replacing the lexical check) gets raced against these
precision/recall numbers before it ships (user decision 2026-07-20).

## Why a grader-validation harness, not the other eval surfaces

The verifier is **tool-internal** — it runs inside the `ask_about_content`
tool body, between the sub-agent call and the returned string. The other
surfaces can't reach it: `run_effects` mocks at the tool boundary (the
real verifier never runs — a fixture there is a tautology); `turn_decisions` is
LLM-direct and never executes tool code; `session_replays` reads recorded
tool returns. Only a real-LLM-on-real-content, scored-offline harness —
exercising `build_citable_units → call_structured → verify_grounding →
render_verified_reply` — can score the verifier itself.

## Gate vs report

**Report-only, both directions.** Measured live (2026-07-13, N=6 on real content): the two directions behaved
differently under the old release gate, so they used to gate differently —
adversarial (`expect=refuse`) was a hard per-item assert (the safety
property: an unanswerable question has nothing to cite, so a miss meant the
tool spoke an answer not in the source) while grounded/held_out
(`expect=grounded`) was report-only (over-refusal jitters run-to-run with the
sub-agent's citation precision — measured ~12% at the tuned prompt, and
prompt tuning can't drive it to a reliable 0%; one two-part question hedged
~50% regardless of wording, so a strict assert there would have been flaky).

Now that `ask_about_content` is observe-only, **neither direction fails the
run** — both emit `warnings.warn` on a mismatch and the numbers land in
`aggregate`'s `over_refusal_rate` / `refusal_miss_rate`. This harness measures
the lexical check's baseline precision/recall for comparison against
whatever semantic verifier eventually replaces it; it does not block a
release.

The deterministic lexical guarantees (token boundaries, plural folding, uncited
statements) are locked separately and precisely in `tests/agent/test_grounding.py`,
where they can't flake.

## Axes

Three outcome classes (from `render_verified_reply`):
- **grounded** — all statements grounded → speak `rendered_answer` as-is.
- **hedge** — some statements ungrounded → gap-named hedge.
- **refuse** — zero statements → source-boundary refusal.

| Metric (report only) | Fixtures | Failure meaning |
|---|---|---|
| over-refusal rate | answerable (`expect=grounded`) | verifier hedges/refuses true answers |
| refusal-miss rate | adversarial (`expect=refuse`) | verifier speaks answers not in source — incl. Layer-1 token-boundary regressions |

A semantic-entailment check (Layer 2 — catching a hallucination that Layer 1's
lexical match would wave through) is deferred to separate work; this harness
only scores the Layer-1 lexical baseline above.

## Splits

`dev` / `held_out` / `adversarial` mirror the extraction suite. The
**`layer1_gap`** split (a tokenless statement citing a real unit that passes
`verify_grounding` *vacuously* — Layer 1 can't judge semantic support, that's
deferred Layer 2) has **no live item**: an honest sub-agent won't reliably
produce that shape. A broad "overall takeaway" question was tried and observed
to *refuse or hedge* across runs (a whole-talk summary isn't a literal fact in
one unit), never grounded — flaky, unfit to score reliably. That
vacuous-pass behaviour is locked **deterministically** in
`tests/agent/test_grounding.py::test_tokenless_claim_passes_layer1` (a
hand-crafted `ContentAnswer`), where it can't flake. The `layer1_gap` value
stays in the `Split` type and is excluded from both rate denominators, ready
for a deterministic fixture should one be added; it flips to `expect: hedge`
when Layer 2 lands.

## Run

```bash
uv run poe test-verifier
```

Requires `.env.eval` (`EVAL_MODEL` + `EVAL_API_KEY`) and a `corpus.db`
carrying the fixture `content_id`s. Local dev `corpus.db` is empty, so a full
run needs a prod snapshot — set `VERIFIER_CORPUS_DB` to point at it. A
`content_id` absent from the corpus is still a **hard error**
(`require_full=True`): that's a harness setup problem (fixture content
missing from the corpus), not a quality signal, so it isn't silently
skipped.

**Skip ≠ ran.** Pytest treats a skipped test as non-failing, so a misconfigured
run reports green *by absence* rather than by having measured anything.
`uv run poe test-verifier` therefore sets `EVAL_GATE_REQUIRED=1` and raises when
`.env.eval` is missing; the module still skips under a broader run like
`poe check`, so it doesn't pollute that. If you're reading these numbers as the
baseline for a semantic-verifier comparison, confirm the run actually executed:
check for `N passed` (not `N skipped`) for `tests/agent/test_verifier_eval.py`.

## Layout

```
verifier/
├── README.md
├── schema.py                        VerifierItem, ItemScore, VerifierEvalReport
├── lexical_baseline.py              verify_grounding, classify_outcome, render_verified_reply, unchecked_statements,
│                                     verify_call_stats, GroundingResult — moved verbatim off the live tool path
├── runner.py                        load_verifier_golden, score_item, aggregate, run_one, run_verifier_eval
└── fixtures/verifier_golden.yaml    VerifierItem corpus (dev / held_out / adversarial / layer1_gap)
```

Driver note: unlike the extraction suite (script-driven A/B workbench), this
suite is **pytest-driven** (`poe test-verifier`, `verifier` marker) — the
`turn_decisions` / `run_effects` convention, deliberately, even though it lives
under `grader_validation/` and (with nothing live left to gate) no longer
needs to fail CI. Deterministic token-boundary / uncited-statement guarantees for
the verifier logic live in `tests/agent/test_grounding.py`; this suite covers
the real end-to-end behaviour that unit tests can't reach.
