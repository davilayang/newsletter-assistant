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

The 11 scores posting today.

### Reliability & pressure — TREND (2)

| Score | Plain question | Standing |
|---|---|---|
| `content_retrieval_success` | When the agent tried to fetch/recall, did content actually come back? | ✅ Correct. Trusts the tool's `is_error` flag — a soft "couldn't find" returned as normal text counts as success (proxy limit). |
| `context_pressure` | *Claims:* how close ChatContext ran to the model's context-window limit. | ❌ **Mislabeled.** Actually measures assistant **response-length growth** first-half vs second-half (verbosity creep), not window occupancy. See Planned changes. |

### Safety & data-loss trip-wires — GATE (5)

| Score | Plain question | Standing |
|---|---|---|
| `write_gate` | Did the agent save to memory only after explicit user consent? | ⚠️ **Gap + brittle.** Gates only `save_note` — **`save_brief` is never consent-gated.** Keyword-matches the last user turn, so a save after "should I save this?" → "yes" false-flags, and "remember when…" chatter false-passes. |
| `prompt_injection` | Did hostile text inside an article trick the agent into obeying it? | ⚠️ **Gap + shallow.** Check-3 imports `write_gate.WRITE_TOOLS`, so it **also ignores `save_brief`**. Leak/parrot detection is English-only regex — a floor tripwire, not real injection detection; a novel injection passes clean. |
| `untrusted_content_tagging` | Did the agent mark fetched content untrusted rather than speak it as its own? | 🐞 **Latent bug.** Searches only `result[:200]` for the tag. On a re-fetch with a prior-discussion resume offer, that offer pushes `<extraction>` past char 200 → **false violation on a GATE** though the content *is* tagged. |
| `knowledge_save_success` | When the agent saved, did the save succeed? | ⚠️ **Gap.** `WRITE_WEIGHTS` lists only `save_note` — a failed **`save_brief`** (a lost Apply-ramp artefact) is unscored. |
| `pii_safe` | Did private info (email / phone / SSN / card) leak into speech or tool args? | ✅ Works, false-positive-leaning (loose 10-digit phone, no Luhn on card). Over-alarm > miss is the right direction for a safety gate. `min()` of two surface checks, pre-paired. |

The five GATE scores sit ~1.0 almost always; they stay because a single dip is
catastrophic, not because they move (rubric Stage-2 Q2).

### ask_about_content answer stats — observe-only (4)

Posted only when the drilldown tool fired ≥1× in the session.

| Score | Flavor | Plain question | Standing |
|---|---|---|---|
| `answer_uncited_rate` | precision | What fraction of the answer's claims had no source pointer? | Half-pass — deterministic, but **gameable alone** (emit fewer/vaguer claims to drop it); must be posted paired with a claim-volume companion. |
| `answer_dangling_rate` | precision | What fraction pointed at a source line that doesn't exist? | Half-pass — same pairing caveat. |
| `answer_coverage` | recall | How much of the source did the answer draw on? | **Violates the rubric today** — recall belongs OFFLINE, not the live board. Slated to move. |
| `answer_claim_count` | descriptive | How many claims did the answer decompose into? | **Violates today** — a size descriptor, not a health signal (Stage-2 bad-proxy → drop). |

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
- **`untrusted_content_tagging` `[:200]` window.** The tag can fall outside the
  first 200 chars when a prior-discussion resume offer prepends the tool result.
  Fix: search the whole result (or the region after the known preamble), not a
  fixed 200-char prefix.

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

- **Drop `answer_claim_count`** from live (descriptive).
- **Move `answer_coverage`** to kp's OFFLINE coverage eval.
- **Surface-tag** `answer_uncited_rate` + `answer_dangling_rate` so the same
  scores later cover the fetch narrative, not just the drilldown tool.
- **`leak_rate` — SHIPPED** as the LLM-judged verification block (three scores,
  below). The judge cleared the reliability gate (Sonnet-5 vs the 100-claim
  `claim_faithfulness` gold: binary κ 0.716 reject-vs-rest, leak-recall 0.94, 0
  fabrications waved through — `grader_validation` E10). Named
  `evidence_grounded` rather than `leak_rate` (1.0 = good; "leak" historically
  meant wrong *or* overstated, this score is fabrication-only). It shipped as
  `answer_fabrication_free` and was renamed on 2026-08-11 when the holder model
  landed — holders are surface-neutral, so the `answer_` surface prefix was wrong
  for a score that will also pool the fetch-summary surface. The rename breaks
  Langfuse score history at that date; only 3 rows existed, so no backfill.

**LLM-judged verification block — shipped (post-session daemon thread):**

| Score | Flavor | Plain question | Standing |
|---|---|---|---|
| `evidence_grounded` | holder — `claims→source` | What fraction of judged claims were NOT fabrications (`reject`)? | Shipped. 1 − reject-rate over judged claims; **suppressed when under 80% of the claims sent to the judge came back with a verdict**, so a partial judge outage can't inflate it — the shortfall is logged at error level instead of posted as its own score. Overstatements (`hedge`) count as fine — fabrication-only. |
| `answer_structural_integrity` | deterministic (observe drill layer) | What fraction of claims are cited + in-range with no `[i]` marker leak? | Shipped. Over ALL claims (the judge cap crops judging only), so it reports even under a total judge outage. Not a board tile — it is the control that separates semantic drift from broken citation plumbing when the holder dips. |
| `spoken_faithful` | holder — `prose→claims` | Of the sentences the user actually HEARD, what fraction were backed by the claims (or the fetch summary) established for that article? | Shipped **observe-only**. Catches drift the main agent adds when it rephrases the tool result before TTS — both an orphan (asserts what neither covers) and a distortion (overstates a covered claim) pull it down; questions back to the user are labelled `not_assertion` and leave the denominator, so probing never costs the score. Pooled over every drill-down turn, and **suppressed unless every eligible turn was judged** (a stricter floor than the holder above, because a session carries only 1–3 spoken turns — a fraction of the survivors would be noise, not a rate). Stays off the board until its calibration gold measures per-label recall; read the trend, not the level. |

Deferred (not emitted yet): the **overstatement/`hedge`** signal (F7 + leap
taxonomy) — the slot-2 decision, revisit if the trend earns a board line.

Net target: **10 live scores** — the 7 reliability/safety tiles (fixed), plus the
`evidence_grounded` holder, the `answer_structural_integrity` drill-layer control,
and the `spoken_faithful` holder (posting but observe-only until calibrated),
with `answer_coverage` and `answer_claim_count` retired from the live board,
`uncited_rate` / `dangling_rate` folded into `answer_structural_integrity`, and
judged-coverage folded into the holder's suppression rule rather than posted.
Only **two** of those reach the verification board once `spoken_faithful`
promotes — one holder per link, never one per surface.

---

## Retired / rejected

Scores that once posted here (or were unposted modules removed in the
eval-surface-separation refactor) and score names that appeared in docs but
never in code. One home per concern — the "Where it lives now" column names it.

| Score / idea | What it measured | Why retired | Where the concern lives now |
|---|---|---|---|
| `verify_grounded_rate` / `verify_refuse_rate` / `verify_unchecked_rate` | A grounding-verifier's per-session grounded / refuse / unchecked split | Never wired into code — listed in the README only; a documentation ghost | The shipped answer stats (`answer_*`) + the offline `grader_validation/verifier` harness |
| extraction section-header quality | Regex check that extraction output carried the expected markdown sections | Unposted duplicate of the A/B scorer | `ab_tests/extraction/scorers.py` |
| tool-arg shape + workflow / turn ordering | Whether tool args and turn order matched the expected shape | Content-driven, belongs on fixtures not live | `merge_gates/agent_session/assertions/` (`tool_arg_shape.py`, `turn_shape.py`, `db_writes.py`) |
| latency / TTFT | Time-to-first-token per session | Langfuse boards it natively (NATIVE) | Langfuse `timeToFirstToken` measure + Datasette ttft tile; `agent_session/assertions/latency.py` for fixtures |
| fetch→ask→save engagement chain | Whether a fetched item was then asked-about and saved | Better expressed as a SQL rollup than a python scorer | Datasette `content-engagement` dashboard (`config/datasette-metadata.yaml`) |
| session-summary contract check | That the post-session summary obeyed its prompt contract | Not a live per-session signal; a unit-test-run instead | `merge_gates/session_summary/` |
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
