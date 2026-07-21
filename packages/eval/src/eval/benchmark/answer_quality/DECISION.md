# ask_about_content answer-shape — decision record

**Not for merge.** Decision-support branch (mirrors PR #453's convention). Review here, then **close (do not merge)** once the maintained regression substrate lands off `main` (branch `feat/aac-answer-regression-gold`, PR #465). This branch preserves the one-time three-arm race — including the rejected Arm D pipeline — as the reproducible record of *how* the answer shape was chosen; it is not the thing you maintain.

> **Naming note:** this record keeps the decision-time package name `answer_quality/`. The maintained substrate was renamed to **`answer_faithfulness/`** (PR #465) — "quality" was vague and overclaimed a fluency axis the gold doesn't measure; the gold scores *source-faithful answering*. Follow the substrate branch for the current name.

## Decision

**Ship the `claims_first` answer shape** for the `ask_about_content` voice tool — the `ContentAnswer` schema emits `claims` **before** `rendered_answer`, so under OpenAI strict `json_schema` decoding the spoken reply is generated conditioned on already-committed, citable claims (grounding-by-construction). Replaces the shipped **answer-first** shape (`C`, `rendered_answer` first). Logged: Notion Decisions `3a4d130d-6131-8167-932f-e7617b002715` (Status = Active), 2026-07-21.

## The arms raced

- **C** (shipped / answer-first) — `rendered_answer` then `claims`.
- **claims_first** (the flip under test) — identical schema, `claims` declared first.
- **D** (reference, rejected) — 3-call `plan → recall-max extract → capped compose` pipeline. Kept here only as the record; **stripped from the maintained substrate** (a rejected pipeline is not worth maintaining).

## Result (N = 31 real post-2026-06-15 prod questions, cross-family jury)

| Measure | C (answer-first) | claims_first | read |
|---|---|---|---|
| **acceptable** (headline) | 0.42 (13/31) | 0.39 (12/31) | **TIE** — McNemar b=2/c=1, 3 discordant → not significant |
| covers required facts (`must_recall`) | 0.71 | 0.69 | tie |
| points at right evidence (`index_correctness`) | 0.55 | **0.65** | claims_first +0.10 |
| over-refuses | 0.10 | **0.03** | claims_first better |
| fabricates (`leak`) | 0.03 (1/31) | 0.06 (2/31) | 1 shared unanswerable + 1 claims_first-only |
| reads consistently aloud | — | — | **not measured** — human read favoured claims_first |

**Verdict rationale:** on a metric tie, the decision falls to the axes underneath, which favour the flip — better evidence-anchoring (+0.10), fewer needless refusals (0.10→0.03), a more consistent human read (an axis the gold does not yet measure), and a verifier-governable architecture (spoken reply ⊆ committed claims). The one extra fabrication (item 30, a negative-polarity "does the source mention X?" manufacture) is **systemic across arms, not caused by the flip** — its levers are model tier (the pending gpt-5 upgrade; a stronger model lifted both arms ~+0.30 acceptable in earlier runs) and a dedicated claim-faithfulness verifier, not the field-order change. Ship `claims_first` as the better-structured base, **not** as "the change that fixed grounding" (it did not).

## Method finding — the per-fact `must_recall` fix (promoted to the substrate)

Jury calibration against the hand verdicts first **FAILED** (0.60 acceptable-agreement) because `must_recall` was scored as a holistic float — two independent cross-family judges diverged, in opposite directions from the reference (one over-credited, one under-credited). Fix: score coverage **per-fact** — mark each load-bearing `must_cover` item present/absent, then compute the fraction. Agreement rose to **0.90**. Two illustrative held-out items:
- *too lenient before:* an answer missing the "templated evaluator prompt filled from the legal doc" fact was hand-graded 1.0; per-fact = 3/4 = 0.75 → correctly not acceptable.
- *too strict before:* an answer that stated all three Booking.com facts (incl. the >95%/85% stats) was jury-graded 0.6; per-fact = 3/3 = 1.0 → correctly acceptable.

This per-fact convention is a permanent upgrade and is carried into the maintained substrate, not this record.

## Revisit caveats

- **N = 31** → the tie is a wide-CI tie, not certified equivalence.
- Bounds: source-faithful answering of single-article spoken questions from post-2026-06-15 prod traffic, clean-shape content. No claim about external truth, other content types, multi-turn, or the systemic fabrication rate.
- Re-run this race only if the answer schema or the extraction contract changes materially; routine prompt/model iteration uses the maintained substrate's single-config + A/B-a-candidate runner instead.
