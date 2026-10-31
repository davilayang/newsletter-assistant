# Verification — open problems (bug → idea bridge)

The **ideation lane**. Reads the shipped foundation (`approaches.md`,
`evaluations.md`) and current status (`README.md`, `decisions.md`), pulls the
verification-relevant bugs, and turns each into a candidate direction to try.
This is where new solutions get seeded — distinct from `decisions.md` (what's
settled). Run a candidate direction down `constraints.md` before pursuing it.

## How this table is maintained

The Notion **Knowledge OS — Bugs** database is the source of truth. This file is
a curated projection of the *verification-relevant* subset — regenerate it after
a bug lands or resolves, same surface-then-confirm discipline `decisions.md` uses
for the Decisions DB. Not every bug appears here; only the ones bearing on
whether the agent's spoken output is grounded.

## Open problems (from the Bugs DB)

Verification-relevant open bugs (status Triaged / In Progress) as of 2026-08-06.
Projection of the "Knowledge OS — Bugs" DB; regenerate on change.

### Spoken-grounding faithfulness (the core of this subsystem)

| Bug (severity) | Surface / failure it hits | Candidate direction |
|---|---|---|
| **Agent confabulates denial of source coverage** — says "the content doesn't mention X" without checking, then `ask_about_content` confirms it *does* (High) | Free main-agent turn (an unverified surface); a fabrication the shipped verifier structurally can't see because it fires *outside* `ask_about_content`. Root: agent treats the injected Topic Card's *highlights* as the *full* source, so absence-from-card reads as absence-from-source. | The sharpest argument for extending scope past the one tool: a known fabrication on an unverified surface. Near-term prompt guard — "never assert the source omits X without calling `ask_about_content`; the Topic Card is highlights, not coverage." Longer-term: a negative-claim ("source doesn't cover…") detector, and this is fresh evidence for the narrative / free-turn scope move. |
| **Agent forces a cross-domain Profile tie-back when no real bridge exists** (Low) | Free-turn faithfulness; a claim-provenance failure (laundering a non-existent bridge as a real one). Root: extraction always populates `transferable_pattern`, model treats a populated field as licence to bridge. | Provenance-class check (is the tie-back grounded or invented?); upstream, let extraction leave `transferable_pattern` blank when the domain doesn't transfer. |

### Reliability preconditions for the verified surface (framing §9.1)

*Not grounding bugs themselves, but silent failures on the one surface verification covers — they must be named before deeper work builds on it.*

| Bug (severity) | Surface / failure it hits | Candidate direction |
|---|---|---|
| **`ask_about_content` returns "content not found" when the upstream fetch failed all tiers** — silent drill-down dead-end (High) | The verified tool itself; failure F01. `fetch_and_cache` logs all-tier-failure but writes no discoverable state the tool can check. | Write a `content_state ∈ (full / snippet_only / unavailable)` signal to the store; the tool returns a structured "unavailable" the LLM can act on, not an empty lookup. |
| **Agent doesn't recover from "not found"** — no retry, no escalation, no user surface (High) | Recovery / remediation on the verified surface; risks confabulation to fill the gap. | Extend the grounding rule so a "not found" return triggers a plain user-facing gap statement + a recovery offer, instead of being treated as opaque. |
| **`tool_calls.is_error` always 0** — fail-soft returns (empty string, "not found") record as success (Med) | Judge-trust / telemetry integrity. Fail-soft outcomes are invisible, so any verification signal built on tool success is blind to them. | Per-tool result-validation predicate (empty / "not found" → `is_error=1`) checked post-call by the dispatcher. |

### Grounding degradation under load

| Bug (severity) | Surface / failure it hits | Candidate direction |
|---|---|---|
| **100-turn session saturates `context_pressure=1.00`** — agent repeats already-said material with cosmetic rephrasing, no fresh substrate to ground in (Med) | Grounding quality decays over a long session; amplified by the "not found" cascade above and the absence of intra-session compaction. | Fix the content-unavailability cause first; add turn-history compaction when pressure crosses a threshold. |

### The verified surface has an unverified link — `prose → statements` (elected next step)

`ask_about_content` is marked VERIFIED, but that verification is **`statements → source`
only** — the semantic judge checks whether each committed statement is grounded in the
article. The link the user actually *hears* — the spoken `rendered_answer` vs the statements
it is supposed to project — is **assumed by construction, never checked**. The chain is
three links, not two:

```
rendered_answer (what user HEARS)  →  statements (committed pointers)  →  source units (truth)
        └──────── prose→statements ────────┘      └──── statements→source ────┘
             ASSUMED (grounding-by-construction)   CHECKED (the κ-0.716 judge)
```

"Grounding-by-construction" (declare statements first, generate prose conditioned on them)
makes the prose *likely* faithful, but "conditioned on" is a soft prior, not a hard
constraint: the prose step can still add an unsupported connective, turn a hedge into an
assertion, or overstate a statement's strength. On a **spoken** surface this assumed link IS
the trust boundary — the user never hears the statements. So grounded statements + drifted prose
= a spoken hallucination the source-judge scores clean. **Verifying the evidence is not
verifying the utterance.** This is broader than failure F09 (below): F09 covers only the
*coverage* direction (prose asserts something no statement covers); the *faithfulness*
direction (prose distorts a statement it does cover) is not logged anywhere else.

**Elected direction (decided 2026-08-10): a `prose → statements` entailment check, focused
first on `ask_about_content`, as a post-session monitor — not a live gate.** Rationale:

- **A second judge call, statements as premise + `rendered_answer` sentences as hypotheses**
  — coverage (no orphan prose) + faithfulness (no distortion of a covered statement).
  Cheaper than the source judge (no source reload; statements are small).
- **Post-session, observe-only, not live.** prose→statements drift is a property of *model ×
  prompt adherence*, not of the content — so the move is to *measure the rate*, not gate
  every turn. Grounding-by-construction is currently an unmeasured assumption; the first
  job is to find out whether it holds. If drift ≈ 0, assumption confirmed, no gate ever
  needed; if non-trivial, the lever is prompt-hardening (or model choice), with a live
  gate only as last resort (the in-hot-path gate was already built then paused for no
  useful live signal — measure before gating).
- **Doubles as a prompt/model-adherence regression signal.** Because the score moves
  when the prompt or model changes, it is exactly what should be watched across a
  prompt-change merge or a model swap (e.g. the gpt-5.6-luna migration).
- **Needs its own small calibration.** Entailment-against-statements is a different task than
  grounding-against-source; do not assume the statements→source judge's κ 0.716 transfers.
  Cheap gold (statement + prose pairs, human ground / distort / orphan labels) before
  trusting the number at scale.

Same three-link gap applies to the extraction-narrative surface once it becomes
grounded-by-construction — and *worse* there, because a whole-article recap is more
prose-heavy and more compressive than a pointed drill-down answer.

### Known holes in the v1 `spoken_faithful` build (shipped 2026-08-10, observe-only)

The elected direction above shipped as one post-session score, `spoken_faithful` =
`entailed / n_sentences`: a Sonnet-5 judge segments the spoken turn into
assertion-bearing sentences and labels each `entailed` / `orphan` / `distorted` against
that turn's drill-down statements plus the extraction narrative for the same content. It was
deliberately merged **before** its calibration gold, so the number is a plumbing
demonstration, not a measurement. Six holes were identified during the build and review and left
open on purpose — recorded here so the calibration work does not re-derive them, and so
nobody reads the live number as if they were closed. The first four, and the sixth, change *which sentences get
flagged*, so closing them AFTER a human gold is labelled would invalidate that gold: the
fix belongs before calibration, not after.

**All six are now closed (2026-08-11)** — see the summary of what actually shipped after
the list. The list below is kept as the statement of each problem; read it with that
summary, not as current behaviour.

1. **The premise is narrower than constraint 12 requires.** The judge sees only the
   statements of the single `ask_about_content` call it is scoring. Constraint 12 says the
   reference set is assembled per-`content_id` from *all* source-derived context for that
   article. So when a session asks three questions about one article, a spoken sentence
   carrying forward what an earlier answer established is grounded in fact but `orphan`
   by construction. A false-positive class that grows with session depth — exactly the
   multi-turn discussion the product is trying to encourage. Fix: union the statements across
   every drill-down on the same `content_id`.

2. **The judge owns its own denominator.** One call both segments the turn and labels the
   segments, so a sentence the judge silently omits does not reduce the numerator — it
   shrinks `n` and *raises* the score. The failure is invisible by construction: an
   omitted sentence and a correctly-skipped question (glue, a question back to the user)
   are indistinguishable in the output. Fix: split the turn deterministically outside the
   judge, pass the fixed segment list in, and require an explicit non-assertion label for
   anything it declines to judge — so declining becomes visible rather than silent.

3. **Statement-grounded and narrative-grounded sentences score identically.** The extraction narrative
   sits in the premise so that narrative-blended prose is not mis-flagged (without it the
   `orphan` axis measures noise), but the narrative is itself unverified — its own check is
   a later phase. A sentence backed only by the narrative therefore counts exactly as clean
   as one backed by a source-checked statement. Consequence: the agent drifting from verified
   statements toward unverified narrative text is a real degradation the score cannot see. Fix:
   a distinct label for narrative-only support, which keeps the posted score single while
   making the substitution visible in the labels.

4. **The judge's verdicts are discarded.** Only the collapsed scalar is posted; the
   per-sentence labels exist for the duration of one post-session process and are then dropped
   (`post_scores_to_langfuse` writes a value and no comment, and the judge is a direct
   Anthropic call, outside both LiveKit's span instrumentation and the `core.llm`
   telemetry chokepoint). So a dip is visible but not diagnosable without re-running the
   judge. This does **not** block the calibration gold — its raw material is the
   *inputs* (statements in `core_llm_calls`, extraction narrative in `tool_calls.result`, spoken turn
   in `events`), all already persisted and reconstructable offline. Fix needs no new
   table: `core_llm_calls` already stores any caller's full input/output payload, and the
   judge is just another caller.

5. **No coverage guard — partial judging is indistinguishable from complete.** The
   scorer skips a turn whose judge call failed and carries on, so if the judge dies on
   two of three turns the score still posts, computed from the one survivor, reading like
   a full measurement. This is exactly the failure the `statements→source` check guards with
   a judged-coverage measure plus a floor that suppresses its headline below 0.8 — the
   pooling was copied from that check without the guard that makes pooling safe. (At the
   time, that check also posted coverage as its own `answer_judged_coverage` score, so an
   outage showed up as a visible 0.0; the holder-model migration on 2026-08-11 folded it
   into suppression + an error log, matching what this hole's fix does here.) Fix: track judged-vs-eligible turns and suppress emission below a
   floor, so a partially-judged session posts nothing rather than a flattering fraction.
   Related but separate: a total failure now logs at error level and the score is simply
   absent, and absence on a dashboard reads as "no sessions ran" rather than "the scorer
   broke" — worth a visible signal once anyone reads this trend.

   **Settled: how a verification check handles a judge outage** (decided 2026-08-11 —
   recorded so it is not relitigated). Every verification check follows one policy:
   **exclude the failed unit, measure coverage, suppress the score below a floor, log the
   failure at error level with enough identity to find it.** The rejected alternative was
   to count a failed judge call as a *failed* unit, dragging the score down. It is
   rejected because a judge failure is a **measurement** failure, not an agent failure,
   and folding it in attributes our infrastructure problem to the agent's behaviour: a
   rate-limited judge would post a low score that reads as drift, the bias is directional
   (outages only ever pull down, never up, so flakiness is indistinguishable from
   regression and always in the alarming direction), and it would destroy the score's
   stated purpose as a *model × prompt-adherence* signal — a dip after a prompt merge no
   longer implicates the prompt if provider reliability moves the same number.
   Suppression says the honest thing instead: *no reading for this session.* **The
   exception is a gate.** A gate asks "may this proceed?", where unknown must answer no,
   so fail-closed (unverified counts as failed) is correct there; a trend asks "how is the
   agent doing?", where unknown must answer "don't know", not "badly". If any of these
   scores is ever promoted from observe/trend to a gate, its outage handling flips with
   it.

   Two things stay per-check rather than shared. **The floor value is picked from that
   check's own data, never copied** — `statements→source` counts statements (dozens per session,
   so a 0.8 floor tolerates several losses) while `prose→statements` counts turns (often 1–3,
   where 0.8 tolerates none), so the same number means very different tolerance. And
   **coverage does not get its own tile on the new checks**: the holder model folds
   coverage into emission-suppression rather than a standalone score, so a new check's
   outage is log-visible but not board-visible — the residual gap noted above. Build the
   policy inline in each check first; only extract a shared helper if the two land
   identical, since a helper parameterised by unit, floor, and emission rule is longer
   than the duplication it removes.

6. **Two calls with identical answer text bind to the same spoken turn.** The statements row
   is joined to its tool call by matching the `rendered_answer` string (the tool result is that
   text wrapped in `<untrusted_content>` tags; the join accepts the bare and the wrapped shape),
   first match wins (`_matching_call`). If two `ask_about_content` calls in one session return
   byte-identical text — a repeated question, or a terse answer that collapses to the
   same wording — both statements rows bind to the *first* call, so the second turn's actual
   delivery is never checked while the first turn's sentences are counted twice in the
   pooled rate. Silent: no error, no skipped turn, just a wrong pairing. Not yet observed
   — a check of production `sessions.db` found no same-session duplicate
   `rendered_answer` (the two duplicate strings that exist are cross-session, and the
   join is scoped per session, so they cannot collide) — but nothing detects it if it
   happens, and the odds rise with session depth. Fix: consume each tool call at most
   once when walking a session's rows in order, so a second identical answer takes the
   second call rather than re-taking the first.

A further issue was found and **fixed** during the same build rather than deferred: the
judge labelled a question the agent asked the user (*"What part of this use case stands
out to you?"*) as `orphan`. A question asserts nothing, so it can be neither grounded nor
ungrounded — and penalising one taxes the articulation-prompting behaviour the product
wants more of. Noted because the same trap applies to any future prose verifier on a
conversational surface: **the unit of judgment must be assertions, not sentences.**

### All six closed (2026-08-11) — before the calibration gold, as planned

Every one of the six changed which sentences get judged or what counts as clean, so they
were closed first and the gold will be labelled against the current behaviour rather than
being invalidated by these fixes. What shipped, and where it differs from the sketch
above:

1. **Premise unions the article's statements** — but *causally*: the statements of every earlier
   drill-down on the same `content_id` up to and including the turn being judged, not the
   whole session's. A later answer cannot have grounded an earlier utterance, and
   including it could only mask real orphans. Still never crosses `content_id`, so a
   cross-article confusion stays visible.
2. **Segmentation moved out of the judge**, reusing `core.grounding.build_citable_units`
   (the sentence splitter with a word-window fallback already used to chunk source
   content) rather than a second splitter. The judge labels a fixed numbered list, and a
   reply that doesn't return exactly one label per segment fails the turn — a silent
   omission can no longer shrink `n` and raise the score. Declining is explicit: the
   question case above now gets a `not_assertion` label (which leaves the denominator)
   instead of being omitted from the output, so "the judge skipped it" and "the judge
   judged it a non-assertion" stopped being indistinguishable.
3. **`entailed_by_narrative`** separates narrative-only support from statement support. The
   posted number is deliberately unchanged — narrative-backed sentences already counted
   clean, so re-scoring them would break the trend for a reason nobody reading the
   dashboard could see. Only the verdicts got sharper. A live judge check confirms the
   model splits the two rather than collapsing both to `entailed`.
4. **Verdicts persist** as `core_llm_calls` rows under `caller_name='spoken_turn_judge'` —
   premise in (statements, narrative, segments), labels out. Written directly rather than
   through the `core.llm` chokepoint, because the judge deliberately bypasses that
   ChatOpenAI-only chain. A failed write logs and moves on: bookkeeping must never lose a
   turn that was successfully judged.
5. **Coverage floor = every eligible turn.** Not copied from `statements→source`'s 0.8: that
   check counts statements (dozens per session, so 0.8 tolerates several losses) while this
   counts spoken turns, typically 1–3, where any loss is a material fraction. Below the
   floor the session posts nothing and logs at error with the judged/eligible counts.
   Turns whose answer was never spoken are not eligible — nothing was heard, so there was
   nothing to verify.
6. **Each tool call is consumed once**, so a second byte-identical answer binds to the
   second call rather than re-taking the first.

Still open after this pass, and unchanged by it: a total scorer failure is still only
log-visible, not board-visible (§5's residual gap), and the extraction narrative in the premise
is still itself unverified — `entailed_by_narrative` makes the reliance measurable but does
not check it.

### Accepted tradeoff — judge health is no longer a board tile (2026-08-11)

The holder-model migration stopped posting `answer_judged_coverage`, the score that
carried the fraction of a session's statements that came back with a judge verdict. What
that costs, stated rather than argued away:

- **A suppression is still board-visible, no log needed.** `answer_structural_integrity`
  posts whenever the session had statements, and `evidence_grounded` posts only when coverage
  clears 0.8 — so *structural present + holder absent* means exactly "suppressed", and it
  is queryable in Langfuse without reading a line of log output.
- **The magnitude is not.** Coverage 0.3 and coverage 0.79 both read as "holder absent".
  The counts survive only in the error log.
- **The band just under full coverage was the real hole, and is now logged.** A shortfall
  that clears the floor (say 9 of 10 statements judged) still posts the holder and never
  trips the error path, so before this it produced no signal anywhere at all. That case
  now logs at warning. This was the one thing the retired score still genuinely saw, and
  it is where a judge degrading gradually would show up first.
- **Residual, accepted:** nothing alerts on either log. Container logs are read by hand,
  so a warning nobody greps is only marginally better than silence. The upgrade, if the
  signal ever earns it, is an alert on the log line — not a second board tile, since a
  measurement-health metric on the board is the clutter the holder model exists to stop.

Scale note for anyone re-opening this: coverage can only land in the silent `[0.8, 1.0)`
band once a session carries **≥5 statements** (with 3 statements the only possible values are 0,
0.33, 0.67, 1.0). Across all of prod to date the deepest session carried 3 statements, so the
band was empty when this was decided — the warning is there for when sessions get deeper,
which is the direction the work is going.

## Standing problems not yet in the Bugs DB

Known holes already recorded in the story-bank docs — candidate ideation seeds
that predate a Bugs-DB row.

| Problem | Where recorded | What it bites |
|---|---|---|
| **Statements aren't forced to cover `rendered_answer`** — spoken prose can assert what no statement covers, so it escapes statement-level checking. | `approaches.md` (failure F09, "uncaught by construction") | detection reach · unit of judgment |
| **Evidence-union prompt smears support across units** — a per-unit verdict silently degrades to per-statement; blocks any span-level verify. | `approaches.md` (Approach 1 accepted holes) | unit of judgment |
| **Cross-statement composition** — individually-grounded statements can still compose into a false whole (D-FActScore, 2402.05629). | `approaches.md` (Approach 1 accepted holes) | detection reach |
| **KP extraction quality gates any shared-substrate move.** Two findings: (a) E7 — KP's atomic claim store over-refuses when used as a verification *target* because its extraction dropped a supporting claim; (b) KP's own extraction-fidelity baseline runs ~93% claim-level grounding, with the residual failures being fact-slot hallucinations (training-data priors leaking into specific-fact fields). KP already names an un-built mitigation — require a source citation on each specific-fact field so a fabricated citation fails validation, i.e. the grounded-by-construction move. If built, cite an **index into pre-numbered source units** (the drill-down's proven, forge-proof handle) rather than KP's proposed raw offset / quote, which can drift or be paraphrase-fabricated. | `evaluations.md` E7 + KP extraction-fidelity baseline | choice of reference to check against |
