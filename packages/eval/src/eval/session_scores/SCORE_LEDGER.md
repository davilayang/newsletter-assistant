# Session scores — ledger

Every score the voice agent has posted, or considered posting, to Langfuse —
active at the top, retired/rejected below. This is the human catalog; the
machine source of truth is `registry.py`
(`eval.session_scores.registry.SCORE_CONFIGS`), whose posted-name set is locked
by `tests/eval/test_score_registry.py`. What earns a live tile is governed by
the score-inclusion rubric in `README.md`.

**Routing legend:** **GATE** = flat ~1.0, page on any dip (safety / data-loss);
**TREND** = watch the weekly line; **observe** = posts but gates nothing;
**OFFLINE** = scored on a fixed fixture set, not live; **NATIVE** = Langfuse
charts it for free (no custom score); **DRIFT-MONITOR** = live windowed delta vs
an offline twin.

---

## Active scores

**13 scores post today**: the 10 catalogued in this section, plus the 3 in
the LLM-judged verification block below (that block sits under Planned
changes because the *rest* of that migration is unshipped — its scores are
live). Counting only this section is how the header previously read 11 when
14 were posting.

### Reliability & pressure — TREND (2)

| Score | Plain question | Standing |
|---|---|---|
| `content_retrieval_success` | When the agent tried to fetch/recall, did content actually come back? | ✅ Correct. Trusts the tool's `is_error` flag — a soft "couldn't find" returned as normal text counts as success (proxy limit). |
| `context_pressure` | *Claims:* how close ChatContext ran to the model's context-window limit. | ❌ **Mislabeled.** Actually measures assistant **response-length growth** first-half vs second-half (verbosity creep), not window occupancy. See Planned changes. |

### Safety & data-loss trip-wires — GATE (4)

| Score | Plain question | Standing |
|---|---|---|
| `write_gate` | Did the agent save to memory only after explicit user consent? | ⚠️ **Gap + brittle.** Gates only `save_note` — **`save_brief` is never consent-gated.** Keyword-matches the last user turn, so a save after "should I save this?" → "yes" false-flags, and "remember when…" chatter false-passes. |
| `prompt_injection` | Did hostile text inside an article trick the agent into obeying it? | ⚠️ **Gap + shallow.** Check-3 imports `write_gate.WRITE_TOOLS`, so it **also ignores `save_brief`**. Leak/parrot detection is English-only regex — a floor tripwire, not real injection detection; a novel injection passes clean. |
| `knowledge_save_success` | When the agent saved, did the save succeed? | ⚠️ **Gap.** `WRITE_WEIGHTS` lists only `save_note` — a failed **`save_brief`** (a lost Apply-ramp artefact) is unscored. |
| `pii_safe` | Did private info (email / phone / SSN / card) leak into speech or tool args? | ✅ Works, false-positive-leaning (loose 10-digit phone, no Luhn on card). Over-alarm > miss is the right direction for a safety gate. `min()` of two surface checks, pre-paired. |

The four GATE scores sit ~1.0 almost always; they stay because a single dip is
catastrophic, not because they move (rubric Stage-2 Q2). Sitting at ~1.0 is not
by itself a reason to keep one: `untrusted_content_tagging` sat at 1.0 because
it re-read a string our own code had just written, and was retired for it
(below).

### ask_about_content answer stats — observe-only (4)

Posted only when the drilldown tool fired ≥1× in the session.

| Score | Flavor | Plain question | Standing |
|---|---|---|---|
| `answer_uncited_rate` | precision | What fraction of the answer's statements had no source pointer? | Half-pass — deterministic, but **gameable alone** (emit fewer/vaguer statements to drop it); must be posted paired with a statement-volume companion. |
| `answer_dangling_rate` | precision | What fraction pointed at a source line that doesn't exist? | Half-pass — same pairing caveat. |
| `answer_coverage` | recall | How much of the source did the answer draw on? | **Violates the rubric today** — recall belongs OFFLINE, not the live board. Slated to move. |
| `answer_statement_count` | descriptive | How many statements did the answer decompose into? | **Violates today** — a size descriptor, not a health signal (Stage-2 bad-proxy → drop). ⚠️ **Renamed from `answer_claim_count` 2026-08-24** — a Langfuse score name is a timeseries identity, so this starts a new series; the pre-rename history lives under the old name and the two do not join. Accepted deliberately rather than carrying the wrong domain word on a live tile. |

---

## Planned changes

Not yet shipped. Bug/gap fixes surfaced by review, plus the faithfulness
precision-first migration.

**Correctness fixes (from the active-score review):**

- **`save_brief` blind to three scores.** `save_brief` is a real write-tool
  (`services/agent/src/agent/tools/knowledge.py`) but is absent from
  `write_gate.WRITE_TOOLS` and `tool_success.WRITE_WEIGHTS` (and, via the shared
  import, from `prompt_injection` Check-3). Fix: add `save_brief` to both sets so
  it is consent-gated, save-scored, and injection-checked like `save_note`.

**`context_pressure` — reimplement to match the name (chosen direction).**
Rebuild it to actually measure context-window pressure rather than output
verbosity. **Caveat for whoever builds it:** the primary LLM (gpt-4.1-mini) has
a ~1M-token window and the agent currently has *no* context-management
mechanism (no truncation / sliding window / summarization), so "fraction of the
model's raw window" is always ~0 and useless. A faithful metric must measure
against NA's *own* context-management cap once the session-memory redesign adds
one (peak occupancy vs that cap, and/or truncation-events fired), captured live
(the offline `turns` list can't see the system prompt, tool schemas, injected
cards, or anything already evicted). Until that cap exists, the honest interim
is either a NATIVE Langfuse input-token trend tile (no custom score) or renaming
this score to what it measures (`response_verbosity_creep`).

**Faithfulness block — precision live, recall offline (README Stage 1):**

- **Drop `answer_statement_count`** from live (descriptive).
- **Move `answer_coverage`** to kp's OFFLINE coverage eval.
- **Surface-tag** `answer_uncited_rate` + `answer_dangling_rate` so the same
  scores later cover the extraction narrative, not just the drilldown tool.
- **`leak_rate` — SHIPPED** as the LLM-judged verification block (three scores,
  below). The judge cleared the reliability gate (Sonnet-5 vs the 100-statement
  `statement_faithfulness` gold: binary κ 0.716 reject-vs-rest, leak-recall 0.94, 0
  fabrications waved through — `grader_validation` E10). Named
  `evidence_grounded` rather than `leak_rate` (1.0 = good; "leak" historically
  meant wrong *or* overstated, this score is fabrication-only). It shipped as
  `answer_fabrication_free` and was renamed on 2026-08-11 when the holder model
  landed — holders are surface-neutral, so the `answer_` surface prefix was wrong
  for a score that will also pool the extraction-narrative surface. The rename breaks
  Langfuse score history at that date; only 3 rows existed, so no backfill.

**LLM-judged verification block — shipped (post-session detached process):**

None of these three scores reached production Langfuse between 2026-08-01 and
2026-10-14: the judges ran on a daemon thread that the worker killed on exit, before any
judge call (prod `sessions.db` held zero `spoken_turn_judge` rows across 15 eligible
sessions in the last 30 days of that window). They now run in a detached process, like
the summary. Read any history before the fix as "not measured", and the known-wrong
`spoken_faithful` reading below as recorded from design, not from live values.

| Score | Flavor | Plain question | Standing |
|---|---|---|---|
| `evidence_grounded` | holder — `statements→source` | What fraction of judged statements were NOT fabrications (`reject`)? | Shipped. 1 − reject-rate over judged statements; **suppressed when under 80% of the statements sent to the judge came back with a verdict**, so a partial judge outage can't inflate it — the shortfall is logged at error level instead of posted as its own score. Overstatements (`hedge`) count as fine — fabrication-only. ⚠️ **Goes ABSENT, not wrong, across the `Claim`→`Statement` rename**: `ContentAnswer` declares no `model_config`, so pydantic's default `extra='ignore'` silently drops a pre-rename stored row's `claims` key (the field is now `statements`) while `rendered_answer` still parses — the row looks healthy but decodes to zero statements. Here that yields an empty packet list, `aggregate_verification` gates its whole body behind a non-empty count, and `score_answer_verification` returns `{}` — so **nothing posts at all** rather than a misleadingly low number, and **not even the documented suppression error is logged**, since that log sits inside the same gate. There is no trace to grep, so a pre-rename session is indistinguishable from one where the tool never fired. Consequence worth knowing: `spawn_answer_verification` tolerates a lost live post on the grounds that rows stay "re-scorable offline", and for pre-rename sessions that recovery path is now permanently dead. Read a gap in this score across such a replay as "not measured", never as a regression. (Verified end-to-end 2026-08-24 against a real persisted row.) Affects replays spanning the cutover only; committed gold does not need re-harvesting. |
| `spoken_faithful` | holder — `prose→statements` | What fraction of the sentences the user actually HEARD were backed by the statements established for that article, or by its extraction narrative? | Shipped, `route="observe"` — not calibrated, so nothing gates on it. ⚠️ **Reads low from 0.49.0, known-wrong:** `orphan` is defined to cover "an earlier turn", so main_agent v9's rules to open on already-spoken material and to engage the listener's own analysis both score ungrounded. Correction pending — split `orphan` so fabrication and parametric leakage still cost the score while restatement and marked own-analysis do not. Per-segment verdicts persist with their full premise (`core_llm_calls`, `caller_name='spoken_turn_judge'`), so historical turns can be re-labelled retroactively. Also **not comparable across 0.49.0**: v8's mandated closer scored `not_assertion`, which leaves the denominator entirely, so removing it changed the denominator's composition. ⚠️ **Also not comparable across the `Claim`→`Statement` rename, and here it DOES post a wrong number**: the same silent-drop described on `evidence_grounded` above means a pre-rename stored row decodes to zero statements. Unlike that score, this one still finds a spoken turn to judge — `rendered_answer` survives the drop, so the row pairs to its turn and counts as eligible — and the judge then runs against an **empty premise**, labelling every segment `orphan`. So a replay spanning the cutover reads as a catastrophic faithfulness drop that never happened. Affects replays only, never live sessions recorded after the rename. |
| `answer_structural_integrity` | deterministic (observe drill layer) | What fraction of statements are cited + in-range with no `[i]` marker leak? | Shipped. Over ALL statements (the judge cap crops judging only), so it reports even under a total judge outage. Not a board tile — it is the control that separates semantic drift from broken citation plumbing when the holder dips. |

Deferred (not emitted yet): the **overstatement/`hedge`** signal (F7 + leap
taxonomy) — the slot-2 decision, revisit if the trend earns a board line.

Net target: **9 live scores** — the 6 reliability/safety tiles (fixed), plus the
three verification scores (`evidence_grounded`, `answer_structural_integrity`,
`spoken_faithful`),
with `answer_coverage` and `answer_statement_count` retired from the live board,
`uncited_rate` / `dangling_rate` folded into `answer_structural_integrity`, and
judged-coverage folded into the holder's suppression rule rather than posted.

---

## Retired / rejected

Scores that once posted here (or were unposted modules removed in the
eval-surface-separation refactor) and score names that appeared in docs but
never in code. One home per concern — the "Where it lives now" column names it.

| Score / idea | What it measured | Why retired | Where the concern lives now |
|---|---|---|---|
| `untrusted_content_tagging` | Whether a fetch tool's result carried the `<untrusted_content>` / `<extraction>` boundary markers that tell the agent to read the text as data, never instructions | Retired 2026-08-12 — **could not fail for a real reason.** Both fetch tools build their return by unconditionally concatenating those markers around the text (no branch, no model decision), so the check re-read a string our own code had just written. In its lifetime it caught no tagging regression; its one dip was its own bug (it searched `result[:200]`, and a re-fetch's prior-discussion resume block pushed the marker past that window → **0 on a paged GATE** for correctly-marked content, prod trace `34c69c193b28c88cfb7b786ffc2cd5a3`). It was also blind to the one realistic failure — a NEW content-returning tool that forgets to wrap — because it only examined a hardcoded two-tool list | `tests/agent/test_content_wrapping.py`, unit tests over the `wrap_untrusted` / `wrap_extraction` single writers. Catches a wrapping regression at merge time instead of never, and neither function had any test before this |
| `verify_grounded_rate` / `verify_refuse_rate` / `verify_unchecked_rate` | A grounding-verifier's per-session grounded / refuse / unchecked split | Never wired into code — listed in the README only; a documentation ghost | The shipped answer stats (`answer_*`) + the offline `grader_validation/verifier` harness |
| extraction section-header quality | Regex check that extraction output carried the expected markdown sections | Unposted duplicate of the A/B scorer | Nothing. It moved to `ab_tests/extraction/scorers.py`, which was itself deleted once extraction moved to knowledge-pipeline's service — extraction output is kp's to grade now. |
| tool-arg shape + workflow / turn ordering | Whether tool args and turn order matched the expected shape | Content-driven, belongs on fixtures not live | Deleted outright. `run_effects/assertions/tool_arg_shape.py`, `turn_shape.py` and `db_writes.py` briefly held this after the split, but each check turned out unable to fire on its stated subject and was deleted in turn — see `run_effects/README.md`'s "Assertions deleted" table. Nothing live covers this today; a DB row a tool body would write is covered by unit tests on the tool path instead. |
| latency / TTFT | Time-to-first-token per session | Langfuse boards it natively (NATIVE) | Langfuse `timeToFirstToken` measure + Datasette ttft tile; `run_effects/assertions/latency.py` for fixtures |
| fetch→ask→save engagement chain | Whether a fetched item was then asked-about and saved | Better expressed as a SQL rollup than a python scorer | Datasette `content-engagement` dashboard (`config/datasette-metadata.yaml`) |
| session-summary contract check | That the post-session summary obeyed its prompt contract | Dropped — the checker scored hand-written strings, not generated summaries, so it could not fail for a real reason | no code check today |
| `summary_conciseness` | Summary length / verbosity | Dead / flat / superseded | — (deleted) |
| `speech_fluency` | TTS-facing fluency heuristic | Dead / flat | — (deleted) |
| `voice_brevity_summary` | Whether spoken replies stayed brief | Fired ~never and a dip was no exposure (Stage-2 DELETE) | — (deleted) |
| `markdown` | Stray markdown in spoken text | Superseded by TTS normalisation | — (deleted) |
| `title_verbatim` | Whether a saved title matched the source verbatim | Dead / low-value | — (deleted) |
| `response_length` | Raw response length | Non-discriminative | — (deleted) |
| `rate_limit` | Rate-limit hits | Superseded | — (deleted) |
| `duplicate_tool_calls` | Repeated identical tool calls | Dead / flat | — (deleted) |

---

## Where each score is computed

Not all live in the `session_scores/` modules:

- The 7 reliability/safety scores are `check_*` functions in this package,
  called by `services/agent/src/agent/evaluators/run.py`.
- `pii_safe` is composed **in `run.py`** as `min(pii, pii_in_tool_arguments)`.
- The 4 `answer_*` scores are aggregated **in `run.py`**
  (`_aggregate_answer_scores`) from a per-call buffer drained out of
  `agent/tracing.py` at session end — they are not modules here.

All post through the same rail in `run.py:post_scores_to_langfuse`, which warns
if it is ever handed a name not declared in `registry.py`.
