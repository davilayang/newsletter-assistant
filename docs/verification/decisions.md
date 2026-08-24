# Verification — decisions, aggregated

**A readable view *into* verification, not a ledger.** The source of truth is the
**Knowledge OS — Decisions** Notion database; this doc groups the
verification-relevant rows by the **design question** each answers, tells the arc
of how that part got its shape, and links every underlying row back to Notion. Read
the themes for the story; use the reference index at the bottom for status +
traceability.

## How this table is maintained

The Notion **Knowledge OS — Decisions** DB is the source of truth (data-source
`36ed130d-6131-8005-93ac-000bc36ee250`; filter to Scope ∈ {`newsletter-assistant`,
`eval`, `extraction`} and a title mentioning grounding / verify / answer / claim /
citation / judge / card). When a decision changes, **update the Notion row first**,
then re-aggregate here. Status vocabulary (from the DB): **Active** (in force),
**Pending** (agreed, not yet enforced), **Reversed**, **Superseded**.

**Vocabulary note:** the per-answer object `ask_about_content` produces was renamed
in code from `Claim` to `Statement` (`core.grounding.Claim` → `Statement`,
`ContentAnswer.claims` → `.statements`). The word "claim" already names
knowledge-pipeline's durable, content-scoped object — one factual statement a
source document makes, extracted at ingest whether or not anyone asks, and
permanently accumulated into entity wiki pages. This repo's object is the
opposite: ephemeral and question-scoped, generated fresh per `ask_about_content`
call and never stored past the session. This doc's prose uses the current name,
`statement`; the bracketed Notion decision titles below (e.g. "claims-first over
answer-first") are unchanged, since they were written under the old name and are
quoted, not translated.

## Decision lineage

The load-bearing arcs — the reversals and retirements are the story, not noise.

```
ANSWER ARCHITECTURE
  3-call recall-max pipeline ──reversed: eval showed 5–7× more fabrication──► constrained single call ✓ live

CITATION CONTRACT
  verbatim-quote match ──lost bake-off: fabrication-prone, fails on transcripts──► index-pointer [i] ✓ live

IN-TOOL VERIFIER (the hot-path gate)
  lexical gate, shipped 0.46.2 ──iterated 0.46.2–0.46.5──► retired 0.46.10 ──► observe-only
      (over-refused: spoke on only ~27% of real answers)                            │
                                                                                    ▼
                                                        semantic check moved OFF the hot path
                                                                                    │
                                                                                    ▼
                                          post-session LLM judge (claude-sonnet-5) ✓ calibrated
                                          (binary κ 0.716 / leak-recall 0.94)

FRONT-DOOR CARDS
  per-turn system-message injection ──ablation: authority-inversion suppressed retrieval──► dropped (default off)
```

## The themes

### 1. Answer architecture — *what shape is the answer?*

The first guardrail was a prompt rubric ([shape rubric + anti-hallucination
clause](https://app.notion.com/36fd130d61318170811cdf02fb0c2cb5), 2026-05-29). The
answer then went structured — and an eval **reversed** the ambitious bet: the 3-call
recall-max pipeline fabricated 5–7× more, so it was cut to a **constrained single
call** ([answer-architecture reversal](https://app.notion.com/3a3d130d6131819289bcd594b1a76bd6),
2026-07-20). The load-bearing mechanism is the **statements-first shape** — statements
committed to source indices *before* the spoken prose, so the prose is a projection
of already-cited statements ([claims-first over answer-first](https://app.notion.com/3a4d130d61318167932fe7617b002715),
2026-07-21). *Live model is `gpt-4.1-mini`; the eval recommended a `gpt-5`-family
upgrade — a separate, not-yet-shipped follow-up.*

### 2. Citation contract — *what do statements point at?*

Statements cite **numbered source units by index**, chosen over brittle verbatim-quote
matching (fabrication-prone, and it fails on near-punctuation-free transcripts)
([cite-by-index + verify](https://app.notion.com/39cd130d6131812f80d7d45101875f33),
2026-07-13). The numbering function is a single-writer shared by production and the
offline eval runners, so prod and eval score against identical indices — no drift.

### 3. The judge — *who checks truth, and is it trusted?*

The semantic check is **one entail primitive**, not a 4-stage chain (decompose is
free — statements are already atomic; align is settled — entail against raw source;
aggregate is trivial). The judge is **`claude-sonnet-5`, cross-family** to the
`gpt-4.1-mini` agent (avoids same-family self-preference; Ollama/Groq/Haiku ruled
out on evidence). **Calibration cleared** against the 100-statement human gold: binary
κ 0.716, leak-recall 0.94 (15/16 fabrications caught, zero waved through). All three
land in one Notion decision ([post-session judge + 3 trust
scores](https://app.notion.com/3b1d130d613181debd8df08271cca553), 2026-07-30).
*Also theme 4 (it ships post-session, not as a live gate) and theme 5 (the scores).*

**Judge selection moved from a hardcoded constant to a config-declared, guarded
lookup.** `claude-sonnet-5` was originally a module constant in
`core.verification`; it is now resolved per call from the `judges.session_scores`
role in `config/models.yaml` (`resolve_runtime_judge`), with the old constant kept
only as the fallback when that role is undeclared. An independence guard
(`core.judges.assert_not_subject`) refuses to resolve a judge that is also
`primary` or `sub_agent_primary` in `models.yaml` — self-judging is now a code
error, not just a design rule — and a declared non-Anthropic judge raises rather
than silently dispatching through the wrong SDK (this module builds `ChatAnthropic`
directly). Fixed alongside it: `spoken_faithfulness.py` had been persisting the
label `anthropic/claude-sonnet-5` for every verdict regardless of which model
actually ran — a false audit trail — and now records the resolved judge.

### 4. Action policy — *what happens when a failure is caught?*

The in-tool **lexical gate was built and shipped** (0.46.2), then **retired**
(0.46.10) — it over-refused, speaking on only ~27% of real answers — collapsing the
tool to **observe-only** ([drop the in-hot-path gate](https://app.notion.com/3a3d130d6131818494e4e65d82f2b858),
2026-07-20). The semantic check moved off the hot path to the post-session judge
(theme 3). Standing rule for any future gate: it **splits by direction** — a hard
floor blocks clear fabrication (safety), softer degradations are reported not
blocked ([release gate split](https://app.notion.com/39cd130d613181e79848cce29075356c),
2026-07-13), so one strict gate on a noisy judge can't suppress good answers.
*Downstream cleanup (execution pending, not a Notion row): the retired lexical
verifier's eval package is slated for deletion — its mechanism was decided against.*

### 5. What we measure — *which signals ship?*

An **inclusion rubric** decides which signals earn a live Langfuse tile vs go
offline ([4-way score rubric](https://app.notion.com/3a3d130d6131818f9672e7aa17f51b57),
2026-07-20), refined to **precision-first**. The first shipped set (part of the
2026-07-30 judge decision) was three flat `answer_*` scores: a fabrication headline,
a judged-coverage guardrail beside it, and a deterministic structural score. The
overstatement / leap signal is **deferred** — E10 showed it noisier than the
fabrication score. *(Scores originate in the theme-3 judge row.)* That flat shape was
**superseded on 2026-08-11** by the holder model below: the headline is now
**`evidence_grounded`**, judged-coverage became a suppression input rather than a
tile, and the structural score moved to the observe drill layer.

**Score model — two stage-holders, surface-pooled** *([decided
2026-08-10](https://app.notion.com/3b8d130d613181c2b7a7f03d06d054f3), **shipped
2026-08-11**; supersedes the flat `answer_*` shape above).* Verification is a chain of two link-types, and each is one **holder**
score, surface-neutral:

- **`evidence_grounded`** — *is the committed evidence real?* The committed
  evidence (drill-down statements today; extraction-narrative statements once theme-7 lands) grounded
  in the fetched source — 1 minus the judge's fabrication rate. Board tile (calibrated
  — κ 0.716).
- **`spoken_faithful`** — *is what the user heard faithful to that evidence?* The
  spoken turn, which the main LLM rephrases from the tool result before TTS, projected
  against the evidence. A drift the source-judge structurally cannot see (it never reads
  the spoken text). Ships **observe-only until its own gold clears calibration**, then
  promotes to a board tile.

Two rules keep it clean: **(a) surfaces pool *within* a stage, not into new tiles** —
the narrative surface's evidence→source signal pools into `evidence_grounded`, its
spoken→evidence signal into `spoken_faithful`, so the board stays at two verification
tiles no matter how many surfaces exist. **(b) Only a calibrated surface enters a
holder** — an uncalibrated judge would pollute the pooled rate, so a new surface ships
observe-only first and pools in after its κ passes. Naming convention that falls out:
**holder = surface-neutral verb-clause (`evidence_grounded`, `spoken_faithful`);
subscore = surface-prefixed (`answer_*`, `narrative_*`)** — the prefix names the layer.
The per-surface subscores + the deterministic `answer_structural_integrity` stay on the
**observe** drill-layer; judged-coverage folds into the emission-suppression logic
rather than a standalone tile.

**A holder dip is an alarm, not a diagnosis — the drill path is what earns it a board
slot.** When a holder drops, four layers say what broke: **(1) which surface** — split
by subscore prefix (`answer_*` vs `narrative_*`); **(2) real drift vs broken judge** —
`answer_structural_integrity` (deterministic control on the observe layer:
fine-while-holder-drops ⇒ semantic, not mechanical) + the suppression log (the holder
absent with an error-level "suppressed: judged N of M" line ⇒ judge outage, not an agent
regression); **(3) what changed when** — correlate onset against the trace `release` /
prompt-label / model tags (`spoken_faithful` is a model×prompt-adherence signal, so a dip
right after a model swap like `gpt-5.6-luna` points at the rephrase step); **(4) the exact
failing unit** — the drill-down statements + numbered source are persisted to `sessions.db
core_llm_calls`, so any flagged answer is re-derivable offline. As of the v1
`spoken_faithful` build (shipped 2026-08-10, its known holes closed 2026-08-11), the
`spoken_faithful` judge's own verdicts are **also retained**: each judged turn is written
as a `core_llm_calls` row (`caller_name='spoken_turn_judge'`, premise in — statements, extraction
narrative, the fixed segment list — labels out), through the same no-new-table path this
paragraph originally proposed. So a dip on this holder now names the exact segment and its
`orphan` (ungrounded addition) / `distorted` (overstated a real statement) /
`entailed_by_narrative` (support came only from the unverified extraction narrative) label, not
just the rate. **What the live holder cannot tell you:
agent-regression vs content-mix drift** — a pooled live rate drops the same either way;
only a fixed-fixture offline twin scored by the same judge isolates it (`live − twin` =
distribution drift). That twin is unbuilt; `spoken_faithful`'s calibration gold doubles
as it. **Structural consequence: the holder is diagnostic only because the layers under
it are kept** — a future "declutter the observe scores" pass that deletes the subscores or
per-unit traces blinds the holder.

**Settled: how any verification check handles a judge outage (decided 2026-08-11).**
One policy, applied to every check on this surface: **exclude the failed unit, measure
coverage, suppress the score below a floor, log the failure at error level with enough
identity to find it.** Rejected alternative: counting a failed judge call as a *failed*
unit, which folds a measurement failure (provider flakiness, a rate limit) into the
agent's trend and biases it only downward — a dip after that would implicate the prompt
or model when the real cause is judge availability. This is a **trend** rule, not a gate
rule: a gate asks "may this proceed," where unknown must answer no (fail-closed); a trend
asks "how is the agent doing," where unknown must answer "don't know," not "badly." If
either of these scores is ever promoted to a gate, its outage handling flips with it. The
floor value is picked per check, not shared: the `statements→source` check suppresses
`evidence_grounded` below **0.8** judged-coverage because it counts
statements — dozens per session, so losing a fifth still leaves a real sample. `spoken_faithful`
(the `prose→statements` check) counts spoken turns instead — typically 1–3 per session — so its
floor is **every eligible turn**: any loss suppresses the session's score entirely rather
than posting a fraction computed from one or two survivors.

### 6. Front-door guardrails — *does prepared context corrupt grounding?*

Prepared cards must **route into verified retrieval, not be spoken as the answer**
([Topic Card = lead, not answer bank](https://app.notion.com/3a1d130d613181738487e3575f507dda),
2026-07-18). A card-ablation eval then found a system-role card structurally
out-ranks the tool-role source and **suppresses** verified retrieval (authority
inversion) → **drop the per-turn Topic Card injection**
([drop Topic Card injection](https://app.notion.com/3a2d130d61318108ba7cea6bd821cacb),
2026-07-19), and the same reasoning generalised to the **Profile Card**
([drop Profile Card injection](https://app.notion.com/3a6d130d6131819eb3a4dd74c12bb4b5),
2026-07-23). Both default off — protecting the grounded path.

### 7. Scope & substrate — *how far, and on what?* (mostly open)

Verification is scoped to the drill-down today; the open moves:

- **The surface × stage grid — the frame the extensions plug into** *(2026-08-10).*
  A "stage" is a link-type (S1 `evidence→source`, S2 `spoken→evidence`); a "surface" is
  the artefact (drill-down statements, narrative statements, a future free turn). The two are
  orthogonal, so the map is a grid, and each **statement-bearing** surface contributes a row:

  | Surface | S1 `evidence_grounded` | S2 `spoken_faithful` |
  |---|---|---|
  | Drill-down (`ask_about_content` statements) | ✅ shipped | ✅ shipped, observe-only |
  | Extraction-narrative (narrative statements) | Phase B | Phase B |
  | Free main-agent turn (no statements) | ✗ no artefact to ground | ✗ nothing to project against |

  Each surface **pools into the existing stage holder**, it does not add tiles. The
  decisive split: a surface with a committed-statements layer (drill-down; the narrative once it is
  grounded-by-construction) fits both stages directly; a surface **without** one (the free
  turn — the [confabulated-coverage-denial bug](open-problems.md) is exactly this) is not
  a smaller version of the same problem, it is *blocked on building a statements layer first* —
  no S1 check exists until the agent commits checkable statements. So "extend verification to
  the free turn" is a build-a-statements-layer task, not a new verification method.
- **Extend to the extraction narrative** — the unguarded, most-heard surface; the
  extraction-narrative row above. Favoured: per-thread `cited_indices` on the threads-first
  narrative (a *lightweight* grounding-by-construction), over a statements-twin (verifies the
  wrong thing) or a full statements-structure mirror of the drill-down (heaviest — gates
  first-audio). A fidelity grader already exists ([faithful / distorted / absent narrative
  grading](https://app.notion.com/3a6d130d613181d89b9ef1a92653ec2d), 2026-07-23). Hard
  dependency: a shared cross-repo citable-unit chunker. *(Pending.)*
- **Typed-claim provenance** — source / user / derived classes + a lineage edge
  ([ADR-018](https://app.notion.com/396d130d613181e79c84d7cb9c578954), 2026-07-07):
  the substrate for capturing the user's *own* claims, not just the source's.
- **KP as single-writer of a shared source-claim _decomposition_** — open, and
  distinct from the already-rejected "KP claims as verification _target_" (that
  over-refused, inheriting KP's extraction misses). Hard-gated on KP extraction
  quality being *proven* first; a future architecture move, not an immediate
  dependency. *(Pending.)*
- **Retrieval vs verify-all** — retrieval is *not* a live arm (0 of 107 real
  questions asked for a specific value; the gold can't decide it). If ever built,
  a long-content pre-pruner, not a replacement. *(Pending.)*

## Reference index — every verification-relevant row (traceability)

Source-of-truth rows, newest first. Status + `Decided` date mirror the Notion DB.

| Decided | Decision (→ Notion) | Status | Theme |
|---|---|---|---|
| 2026-08-11 | [Judged-coverage is a suppression input, not a board score](https://app.notion.com/3b9d130d613181448158c55201491226) | Active | 5 |
| 2026-08-11 | [Holder scores are surface-neutral — accept the Langfuse history break](https://app.notion.com/3b9d130d6131815480aef4d79b3532cd) | Active | 5 |
| 2026-08-11 | [prose→claims suppresses below full coverage; claims→source keeps 0.8](https://app.notion.com/3b9d130d613181cb8ff7c7598f3fc128) | Pending | 5 |
| 2026-08-11 | [Spoken-turn segmentation moved out of the judge; echo-back alignment](https://app.notion.com/3b9d130d6131815b8b01ff21f36f76cc) | Pending | 5 |
| 2026-08-10 | [Verification scores = two surface-pooled stage-holders](https://app.notion.com/3b8d130d613181c2b7a7f03d06d054f3) | Active | 5, 7 |
| 2026-07-30 | [Post-session judge + 3 trust scores](https://app.notion.com/3b1d130d613181debd8df08271cca553) | Active | 3, 4, 5 |
| 2026-07-23 | [Drop per-turn Profile Card injection](https://app.notion.com/3a6d130d6131819eb3a4dd74c12bb4b5) | Active | 6 |
| 2026-07-23 | [Narrative-fidelity grading (faithful/distorted/absent)](https://app.notion.com/3a6d130d613181d89b9ef1a92653ec2d) | Active | 7 |
| 2026-07-21 | [Ship claims-first answer shape](https://app.notion.com/3a4d130d61318167932fe7617b002715) | Active | 1 |
| 2026-07-20 | [Answer-architecture reversal → constrained single call](https://app.notion.com/3a3d130d6131819289bcd594b1a76bd6) | Reversed | 1 |
| 2026-07-20 | [Drop the in-hot-path grounding gate → observe-only](https://app.notion.com/3a3d130d6131818494e4e65d82f2b858) | Active | 4 |
| 2026-07-20 | [Simplify Langfuse scores (4-way inclusion rubric)](https://app.notion.com/3a3d130d6131818f9672e7aa17f51b57) | Active | 5 |
| 2026-07-19 | [Drop per-turn Topic Card injection](https://app.notion.com/3a2d130d61318108ba7cea6bd821cacb) | Active | 6 |
| 2026-07-18 | [Topic Card is a lead, not an answer bank](https://app.notion.com/3a1d130d613181738487e3575f507dda) | Active | 6 |
| 2026-07-13 | [Extraction grounding: cite-by-index + verify](https://app.notion.com/39cd130d6131812f80d7d45101875f33) | Active | 2 |
| 2026-07-13 | [Verifier release gate split — safety hard, quality report](https://app.notion.com/39cd130d613181e79848cce29075356c) | Active | 4 |
| 2026-07-07 | [Typed-claim provenance (ADR-018)](https://app.notion.com/396d130d613181e79c84d7cb9c578954) | Active | 7 |
| 2026-05-29 | [ask_about_content shape rubric + anti-hallucination clause](https://app.notion.com/36fd130d61318170811cdf02fb0c2cb5) | Active | 1 |

*The retired lexical-verifier eval-package deletion (theme 4 tail) is tracked in
code, not a Notion decision row, so it has no link here.*
