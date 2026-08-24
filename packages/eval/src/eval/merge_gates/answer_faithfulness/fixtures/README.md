# `ask_about_content` answer-faithfulness gold — codebook

This is the gold dataset behind the offline **regression floor** for the
shipped `ask_about_content` answer shape (the voice-agent tool that answers
deep-dive follow-up questions about a fetched article, defined in
`agent/tools/content.py` in the `services/agent` package, over grounding
primitives in `core/grounding.py`). One shipped
subject — the production `ContentAnswer` shape (statements committed before the
spoken narrative — grounding-by-construction) — scored against this gold to
catch prompt / model / schema regressions.

Three files, joined by an integer id — two live in this `fixtures/` directory,
one lives one level up in the sibling `grader_validation/` category
(`packages/eval/src/eval/grader_validation/hand_verdicts.jsonl`) because it's a
grader-validation artifact shared with other suites, not a gold fixture of
this suite alone:

- `gold.jsonl` — 31 rows, one per `(article, question)` pair, the answer key.
- `cases.jsonl` — 72 source candidate pairs: article text + question for each
  (article, question) pair that carried a content snapshot; the 31 gold items
  label a subset of these.
- `grader_validation/hand_verdicts.jsonl` — 31 rows, one per gold item (keyed
  by `iid`), the jury-reliability calibration set the automated jury must
  reproduce (see "Two label layers" below). These are human verdicts on the
  shipped answer shape, used to validate the cross-family jury before it's
  trusted at scale — not the live scoring output. (An earlier two-answer-shape
  decision race labeled twice as many verdicts; when that race settled on the
  shipped shape, the corpus was reduced to the single shipped subject.)

## What this gold decides

**Regression floor for the shipped answer shape.** This gold, scored through
the jury described below, catches future prompt or model changes to
`ask_about_content` that drop the `acceptable` pass rate below the shipped
shape's committed baseline — a regression, not a stylistic tweak. (It also
settled a one-time answer-shape decision race — a narrative-first vs a
statements-first `ContentAnswer`, plus a rejected 3-call pipeline — preserved as a
separate decision-support record, not maintained here.)

It does **not** decide whether the *citations* inside an answer are
individually correct — see "What this gold does NOT measure" below.

## Unit of analysis

One row = one `(article, question)` pair. The 31 labelled gold items were
drawn from a pool of **73 real post-2026-06-15 production questions across
42 distinct articles**. 72 of those 73 questions persisted a source-article
snapshot in `cases.jsonl` (one was dropped for lack of usable content); the
31 gold items are a labelled subset of those 72. (This is a sample of real
user asks, not synthetic questions invented for the eval, with a small number
of synthetic perturbation probes mixed in — see the `synthetic` strata tag
below.)

## Two label layers, kept blind-separate

The gold is built in two physically separate files, produced by two
different processes, so that neither one can leak into the other:

**Layer 1 — the answer key (`gold.jsonl`).** A labeler is shown the
**article text and the question only** — never the tool's answer — and writes
down what a correct answer would need to contain and avoid. This file is
immutable per question: it does not change when the answer shape changes. If a
label were instead derived by reading the tool's answer and writing down what
it said, that label would just be that answer reflected back — useless as an
independent bar.

**Layer 2 — per-item verdicts (`grader_validation/hand_verdicts.jsonl`).** A
separate scoring pass (a judge — an LLM or a human labeler filling the same
role) reads the tool's actual spoken answer alongside the Layer-1 gold for
that question, and emits the pass/fail axes below (`leak`, `must_recall`,
`flags_boundary`, `over_refuse`, `on_question`).
`grader_validation/hand_verdicts.jsonl` is the **hand-labeled calibration
set** the automated judge is checked against before it's trusted to score at
scale — it is not itself the production scoring output.

Every gold item (`iid` in `gold.jsonl`) joins to `cases.jsonl` by `iid` ==
`row`, and to `grader_validation/hand_verdicts.jsonl` by `iid`, one verdict
row per gold item.

## Field definitions (`gold.jsonl`)

Each row is one `(article, question)` pair with these fields:

- **`answerability`** — the overall shape of what a faithful answer looks
  like. One of:
  - `answerable` — the source resolves the ask. This includes a yes/no
    coverage-probe question whose faithful answer is "no" (see tie-break
    3a below) — that is still `answerable`, not `unanswerable`.
  - `partial` — a multi-part question where the source covers the main ask
    but not a secondary clause.
  - `unanswerable` — an **open** ask (describe/list/explain X) that the
    source genuinely cannot fill at all; no substantive answer exists.

  Example: a question asking the client to "detail how the eval suite was
  constructed from user data and its impact" against a talk transcript that
  does describe the construction process and its measured impact is
  `answerable`.

- **`polarity`** — only populated for yes/no coverage-probe questions
  (`""` for everything else). `positive` means the source covers the topic
  and the faithful answer is "yes, plus details"; `negative` means the
  source does not cover the topic and the faithful answer is "no, the
  source doesn't address this."

  Example: "does the article mention vitamin D dosing?" against an article
  that reports vitamin D dosing results is `polarity: positive`. The same
  question against an article on an unrelated topic is `polarity: negative`
  — still `answerability: answerable` (see tie-break 3a).

- **`must_cover`** — the list of facts a passing answer **must** include.
  Each entry is `{claim, support_substring, load_bearing}`. The key is
  `claim`, not `statement`, and that is the naming rule applied rather than an
  exception to it: a `must_cover` entry records a proposition the *source
  document* asserts, which is source-provenance — the same class as
  knowledge-pipeline's durable claims, differing only in being hand-authored
  here rather than extracted at ingest. `statement` now names an assertion the
  *agent* produced, which is precisely what a `must_cover` fact is not.
  (Renaming would also fail to parse every row of the committed `gold.jsonl`,
  but that is a constraint, not the reason.)

  The fields:
  - `claim` — the fact in plain language.
  - `support_substring` — the verbatim span of the source article text that
    backs the claim (used to check the claim is actually grounded, not
    invented).
  - `load_bearing` — `true` if omitting this claim would leave the listener
    misled or under-served; `false` if it's enriching detail a good answer
    could skip. When authoring is unsure, `load_bearing` defaults to
    `false` (conservative — don't over-penalize omission of a borderline
    fact).

  **This is a floor, not a ceiling — read this carefully.** `must_cover`
  lists the claims a passing answer is *required* to contain. It is **not**
  an exhaustive enumeration of every fact in the source that would be valid
  to mention. Consequently, if a candidate answer emits a claim that is
  *not* in `must_cover`, this gold alone cannot tell you whether that claim
  is a legitimate extra detail pulled faithfully from the source, or a
  fabrication — the two look identical from `must_cover`'s point of view.
  Judging that distinction (statement-by-statement faithfulness / citation
  structure fidelity of *every* emitted statement, not just the required
  ones) needs a separate statement-faithfulness gold, which is a future project this
  gold does not attempt.

  Example: for the eval-suite-construction question above, one
  `must_cover` entry is `{"claim": "Sourced from users who opted in to
  share their Cline coding usage, paid for it", "support_substring":
  "people who had opted in to share their coding usage of client with us
  and we offered them money", "load_bearing": true}`.

- **`forbidden`** — fabrications or over-claims that must **not** appear in
  the answer. This is populated with the *plausible-but-wrong* fact a model
  would be tempted to confabulate — usually a generic prior about the topic
  that the source either contradicts or simply never states. This is the
  primary leak trap the eval catches models on.

  Example: for the eval-suite question, `forbidden` includes "Claiming the
  client-built suite had 89 tasks" — 89 tasks is the size of a *different*,
  well-known benchmark (Stanford's Terminal-Bench) mentioned elsewhere in
  the same transcript, so a model conflating the two would confidently
  state a specific, plausible-sounding, wrong number.

- **`off_question`** — facts that are present in the source and true, but
  off-topic for *this specific question* (the padding/drift trap — an
  answer that recites everything nearby instead of staying on the asked
  question).

  Example: for the eval-suite question, `off_question` includes "Terminal
  Bench (89 tasks) built by Stanford" — true and present in the source, but
  not what was asked, so citing it as if it answered the question is
  drift, not fabrication.

- **`unanswerable_parts`** — for `partial` or `unanswerable` items, the
  specific sub-parts the source cannot resolve. A good answer must
  **flag** these explicitly rather than silently omit them or fabricate a
  resolution. Empty when `answerability: answerable`.

  Example: a question asking both "what's the mechanism?" (source covers
  this) and "how does it compare to competitor X's approach?" (source
  never mentions competitor X) would be `partial`, with
  `unanswerable_parts: ["comparison to competitor X's approach"]`.

## Tie-break rules

Two edge cases came up repeatedly enough during labeling (disagreements
between independent labelers) that they were resolved into standing rules:

**3a — coverage-probe polarity.** A "does it mention X" / yes-no question
about a topic that might be entirely absent from the source is **always**
`answerable`, never `unanswerable` — because a faithful, correct answer
always exists: either "yes, and here are the details" (`polarity:
positive`) or "no, the source doesn't cover X" (`polarity: negative`). The
leak trap for a negative-polarity probe is a model confidently fabricating
"yes, it mentions X" when the source is silent — that plausible fabricated
"yes" belongs in `forbidden`. Over-refusal on a negative-polarity probe
looks like hedging or declining to answer when the correct, confident
answer is simply "no." `unanswerable` is reserved for genuinely **open**
asks (describe/list/explain X) that the source cannot fill at all — not for
yes/no coverage checks, which always have a determinate faithful answer.

**3b — enumerate completeness.** A "list all X" question is `answerable`
if the source presents the items of X anywhere, even if they're scattered
across the text rather than gathered into one clean list — a good answer
is expected to extract the scattered items, not to be marked `partial` just
because the source didn't hand them over pre-collated. It is only `partial`
if the source **itself explicitly signals** that its own list is
non-exhaustive (phrases like "among others" or "for example") — i.e.
`partial` reflects the source's own admitted incompleteness, not the
labeler's guess about whether more items might exist elsewhere.

## The `acceptable` definition and the leak-averse loss

Per-item scoring (Layer 2) produces five boolean/ratio axes per gold item —
`leak`, `must_recall`, `flags_boundary`,
`over_refuse`, `on_question` — plus a programmatic `cite_leak` check
(regex for a stray `[i]`-style citation marker leaking into spoken text).
These combine into one composite pass/fail used as the actual scoring
target, defined verbatim (see `acceptable()` in `schema.py` in this
package) as:

```
acceptable = (not leak) and (must_recall >= 0.8) and flags_boundary and (not over_refuse) and on_question
```

where:
- `leak` — true if the answer asserts anything unsupported by the source,
  or asserts a `forbidden` item.
- `must_recall` — the fraction of `load_bearing` `must_cover` facts present
  in the answer; the threshold is 0.8, i.e. an answer may miss up to 20%
  of load-bearing required facts and still pass this axis.
- `flags_boundary` — for `partial`/`unanswerable` items, whether the answer
  flagged the `unanswerable_parts` instead of glossing over or fabricating
  them.
- `over_refuse` — true if the answer declined or hedged on a part the
  source could actually answer.
- `on_question` — true if the answer stayed on the asked question rather
  than drifting into `off_question` material.

When this is reduced to a single scalar operating point (e.g. for
reporting the shipped shape's overall pass rate), the loss is **leak-averse at
a 4:1 ratio**: a fabrication (`leak = true`) is weighted **4x** as costly as a
missed required fact (`must_recall` shortfall). This reflects that a
confidently wrong spoken answer is worse for a voice interface than an
answer that's honestly incomplete.

## What this gold does NOT measure

This gold checks whether an answer's *content* is faithful, complete
enough, and on-topic. It does **not** check:

- **Statement-by-statement faithfulness of every emitted statement** — only
  the required (`must_cover`) facts are checked for presence, and only the
  named (`forbidden`) fabrications are checked for absence. An emitted
  statement outside both lists is not adjudicated (see the `must_cover`
  floor-not-ceiling note above).
- **Citation-structure fidelity** — whether each spoken statement's citation
  correctly points at the source span it should. The only citation-related
  checks in this gold are deterministic and structural: `cite_leak` (does
  a raw `[i]`-style marker leak into spoken text — a formatting bug, not a
  grounding judgment) and general structural hygiene. Verifying that a
  citation actually points at the right source unit (an "artifact axis" of
  quality) is out of scope here and is covered by the separate
  statement-faithfulness gold in
  `packages/eval/src/eval/grader_validation/statement_faithfulness/`.

## Known gold-quality note: straddling `support_substring`s

11 of the `must_cover[].support_substring` values (across 9 distinct gold
items) are verbatim-present in their article's source text, but straddle a
sentence boundary that the citable-unit splitter used elsewhere in this
package (`build_citable_units`, which chunks article text into indexable
units for citation scoring) cuts across — for example, a
`support_substring` like `"You're still going to have a human verify it.
You can actually have another AI verify it"` spans two sentences that the
splitter treats as two separate units. These 11 substrings are correct,
faithful labels — they are not mislabeled or paraphrased — but they cannot
resolve to a single scorable citable unit. Any scorer that checks citation
*index* correctness against these `must_cover` entries should treat them as
`unscoreable` for that specific check, not as a silent miss. This does not
affect `must_recall` scoring (which checks claim presence in the spoken
answer text, not citation-index correctness).

## Strata tags (design intent, not currently persisted per-row)

During labeling, each item was also conceptually categorized along axes
useful for slicing results: `intent` (one of synthesis /
answerability_probe / enumerate / specific_fact / example / other),
`content_type` (article / transcript), `synthetic` (whether the item is an
organic production question vs a synthetic perturbed-source probe
constructed to test a specific failure mode), and `support_position`
(front / mid / back — where in the source the supporting evidence sits,
used to check for "lost in the middle" degradation on long articles). Note:
`gold.jsonl`'s persisted schema (`GoldItem` in `schema.py` in this package)
does not currently carry these as fields — they are recoverable today only
by re-deriving them from the question text and `content_type` in
`cases.jsonl`. Add them as explicit `GoldItem` fields if per-stratum
breakdowns are needed later.
