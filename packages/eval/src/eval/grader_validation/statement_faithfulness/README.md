# statement_faithfulness

Gold dataset for the **artifact axis** of the voice agent's `ask_about_content` tool
(defined in `services/agent/src/agent/tools/content.py`, over grounding primitives in
`packages/core/src/core/grounding.py`): does a single emitted statement faithfully
represent its source, or is it a fabrication / overstatement? Sibling to
[`answer_faithfulness`](../../merge_gates/answer_faithfulness/) — that one is an
answer-level regression floor catching *missed* content; this one labels *fabricated*
content at the **statement** unit. See
[`../../../../STYLEGUIDE.md`](../../../../STYLEGUIDE.md) for the cross-surface
conventions this follows.

## Role — grader-validation (calibration tooling)

Not a decision race and not a regression floor. This surface **hand-labels a
gold** (100 statements, ternary ground/hedge/reject) and **validates a blind judge**
against construction intent before that judge is trusted to score at scale
(blind Fable labels matched intent 22/26, κ=0.73). The verify-method decision
race (A/B/C — how to *automatically* verify a derived statement) is the **deferred
consumer** that will build on these labels; it is not in this surface.

A second consumer already shipped: `calibrate.py` runs the production judge
(`core.verification.judge_statement`, Sonnet-5 — cross-family to the
gpt-4.1-mini agent under test) over the full 100-statement `screen_gold` and
reports the agreement numbers the post-session `evidence_grounded`
Langfuse score (`packages/eval/src/eval/session_scores/answer_verification.py`)
had to clear before it was trusted to post: ternary Cohen's κ, a binary
reject-vs-rest κ (the decision-relevant collapse — the trust score only
penalises `reject`), leak-recall (recall on gold `reject`, i.e. what
fraction of true fabrications the judge actually caught), and a
gold-vs-judge confusion matrix. Result: binary κ 0.716, leak-recall 0.94, 0
fabrications waved through.

## Subject

Each emitted statement `(content_id, statement_text, cited_indices)` from the
`ask_about_content` answer path. Statements are **harvested** from real arm runs
(`answer_faithfulness/fixtures/arm_outputs_<arm>.jsonl`, exploded one row per
emitted statement via `harvest.explode`) plus an Opus-**constructed** controlled half
that guarantees leap-type coverage the wild distribution can't. "Gold" = the
human-adjudicated *label*, not model-free inputs.

## Axes

- **Label (ternary, judge-scored then human-adjudicated):** `ground` /
  `hedge` / `reject` against the numbered source — a genuinely semantic axis, so
  a blind **cross-family** subagent jury (Fable; the arms are gpt-4.1-mini)
  labels against `label_io.build_labeling_packet`, and every `reject` + every
  negative-polarity statement is human-adjudicated.
- **Leap type (categorical):** one of a 6-type taxonomy tagged on every
  non-ground statement (the slugs + their definitions are in the codebook —
  [`fixtures/README.md`](fixtures/README.md)).
- **Strata (deterministic, pure):** `harvest.stratum_tags` tags each statement
  `uncited` / `dangling` / `neg_polarity` for coverage — offline, no network.

## Gate vs report

**Report-only — gates nothing live.** This is the labeling instrument; it emits
labels + a judge-validity κ, it does not block a merge. The committed gold
(`fixtures/screen_gold.jsonl`) is the artifact a future verify-arm race asserts
against.

## Run

The label flow is hand-run (no runner — `langchain_anthropic` isn't wired and a
same-family judge self-prefers):

```bash
# harvest emitted statements from the answer_faithfulness arm dumps (offline)
uv run python -c "from eval.grader_validation.statement_faithfulness.harvest import harvest; print(len(harvest()))"
```

Then dump blind labeling packets (`label_io.packets_for_pilot`), score with a
cross-family subagent jury, ingest verdicts (`label_io.ingest_ternary_verdicts`),
and check agreement (`label_io.ternary_agreement` → Cohen's κ). Offline unit
tests: `tests/eval/test_statement_faithfulness_gold.py`.

To (re-)calibrate the production judge against the committed gold — e.g.
after a judge model swap — run `calibrate.py`, which builds the same
labeling packet the gold was adjudicated under
(`label_io.build_labeling_packet`) for every `screen_gold` statement, calls
`core.verification.judge_statement` concurrently, and prints
`score_agreement`'s `CalibrationReport` (κ, binary κ, leak-recall,
confusion matrix):

```bash
uv run python -m eval.grader_validation.statement_faithfulness.calibrate
# JUDGE_MODEL=<model-id> to calibrate a different judge model (default: judge_statement's own default)
```

## Dataset semantics

The per-item field codebook (join keys, ternary definitions, the locked
hedge/reject + number-distortion tie-break rules, the statement≠answer scope
boundary, leap taxonomy, provenance + validity κ) lives in
[`fixtures/README.md`](fixtures/README.md).

## Verdict vocabulary — statement vs answer are different units

`ground` (statement verdict, ≈ "grounded") and `reject` (statement verdict, ≈
`refuse`'s answer-level counterpart) sound like synonyms across the two
verifiers but are **deliberately left uncoupled** — don't merge them into one
verdict enum.
They score different units of analysis: `ground`/`reject` on the statement side
is a per-statement verdict and carries a leap-type classification plus
`hedge_quality`, neither of which the per-answer verifier (which produces
`grounded`/`refuse` on the whole answer) has an analog for. Collapsing the
two loses that extra structure on the statement side.

Moved here from `packages/eval/STYLEGUIDE.md` on 2026-09-06: it is a rule
about two named verifiers, not a convention every eval surface follows.
